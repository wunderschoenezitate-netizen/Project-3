"""Private Telegram checkout using the existing Boost catalogue and invoices."""
import hashlib
import json
import logging
import os
import re
import secrets
import time
from decimal import Decimal

import boost
import payment_config as cfg
import shkeeper_api
from boost_status import lookup_status


def button(label, data):
    return {"text": label, "callback_data": "shop:" + data}


def digest(name):
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def clear(db, user):
    with db:
        db.execute("DELETE FROM settings WHERE key=?", (f"shop:{user}",))


def save(db, user, **state):
    with db:
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                   (f"shop:{user}", json.dumps(dict(state, expires=int(time.time()) + 900))))


def load(db, user):
    row = db.execute("SELECT value FROM settings WHERE key=?", (f"shop:{user}",)).fetchone()
    state = json.loads(row[0]) if row else {}
    if state and state["expires"] < time.time():
        clear(db, user)
        return {}
    return state


def checkout(db, user, state, token, coin):
    if token != state.get("token") or coin not in shkeeper_api.available_coins():
        raise ValueError("This quote expired or the coin is offline. Start again with /social.")
    # Limit unpaid invoices without storing customer links in the rate counter.
    now = int(time.time())
    limit_key = f"shop_limit:{user}"
    # Consume this exact quote once, before contacting the payment service.
    with db:
        used = db.execute("DELETE FROM settings WHERE key=? AND value=?",
                          (f"shop:{user}", json.dumps(state))).rowcount
        if used:
            previous = db.execute("SELECT value FROM settings WHERE key=?", (limit_key,)).fetchone()
            recent = [t for t in json.loads(previous[0]) if now - t < 600] if previous else []
            if len(recent) >= 5:
                raise ValueError("Too many invoice requests. Try again in ten minutes.")
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (limit_key, json.dumps(recent + [now])))
    if not used:
        raise ValueError("This quote is no longer active.")

    def invoice(currency, number, total, fiat):
        if Decimal(total) != Decimal(state["total"]):
            raise ValueError("The price changed. Request a new quote with /social.")
        return shkeeper_api.create_invoice(currency, number, total, fiat)

    return boost.create_order(db, state["service"], state["link"], state["quantity"], coin, invoice=invoice)


def route(db, user, send, data="home", text=None):
    home = [button("🔄 Refresh products", "home")]
    support = (os.getenv("BOOST_BOT_USERNAME") or "adele_boosts_bot").lstrip("@")
    footer = [button("🧾 Track order", "track"), {"text": "💬 Support", "url": "https://t.me/" + support}]

    def show(message, rows):
        send(user, message, {"inline_keyboard": rows})

    try:
        state = load(db, user)
        if text is not None:
            if not state or "token" in state:
                return False
            text = text.strip()
            if state.get("track"):
                clear(db, user)
                show(lookup_status(db, text, "/track"), [home])
            elif "link" not in state:
                link = boost.validate_link(text)
                save(db, user, service=state["service"], link=link)
                send(user, "Send the quantity as a whole number, or /cancel.")
            else:
                if not re.fullmatch("[0-9]{1,10}", text):
                    raise ValueError("Send a whole number, or /cancel.")
                qty = int(text)
                entry, link = boost.check_line(boost.catalogue(db), state["service"], state["link"], qty)
                if entry["markup"] is None or qty < entry["direct_min"]:
                    raise ValueError(f"Minimum quantity for direct payment is {entry['direct_min']}.")
                total = boost.cents_up(boost.line_price(entry["rate"], qty, entry["markup"], entry["fixed"]))
                token = secrets.token_hex(8)
                rows = [[button(cfg.COIN_LABELS[c], f"pay:{token}:{c}")] for c in shkeeper_api.available_coins()]
                if not rows:
                    raise ValueError("Payments are temporarily offline.")
                save(db, user, service=entry["id"], link=link, quantity=qty, total=str(total), token=token)
                show(f"{entry['label']} × {qty}\n{link}\nTotal USD ${total}\n\nChoose a coin to create an invoice.",
                     rows + [home])
            return True

        if data.startswith("pay:"):
            _, token, coin = data.split(":", 2)
            order = checkout(db, user, state, token, coin)
            number = order["order_id"]
            show(f"🧾 {number}\nSend exactly {order['amount_crypto']} · {cfg.COIN_LABELS[coin]}\n"
                 f"{order['address']}\n\nExpires in {cfg.ORDER_TTL // 60} minutes.\n/track {number}",
                 [[button("🧾 Check payment", "status:" + number)], home])
            return True
        if data.startswith("status:"):
            show(lookup_status(db, data[7:], "/track"), [[button("🧾 Check payment", data)], home])
            return True

        clear(db, user)
        if data == "track":
            save(db, user, track=True)
            send(user, "Send your BO- or BG- order number, or /cancel.")
            return True
        reason = boost.closed_reason(db)
        if reason:
            raise ValueError(reason)
        products = boost.products(db)
        if not products:
            raise ValueError("No products are available right now.")
        platforms = list(dict.fromkeys(p["platform"] for p in products))
        if data in ("home", "refresh"):
            buttons = [button(name, "platform:" + digest(name)) for name in platforms]
            rows = [buttons[i:i+3] for i in range(0, len(buttons), 3)]
            show("🔖 Please choose a product category:", rows + [[button("🔄 Refresh products", "refresh")], footer])
            return True
        kind, ident, page = (data + ":0").split(":")[:3]
        offset = int(page) * 10
        if kind == "platform":
            items = [p for p in products if digest(p["platform"]) == ident]
            title = items[0]["platform"]
            buttons = [button(p["kind"] or p["name"], "product:" + digest(p["name"])) for p in items]
            back = "home"
        elif kind == "product":
            product = next(p for p in products if digest(p["name"]) == ident)
            title = product["name"] + " · USD per 1,000"
            buttons = [button(f"{e['tier'][:32]} · ${e['per_1000']}", f"service:{e['id']}")
                       for e in product["items"] if e["direct_min"] <= e["max"]]
            back = "platform:" + digest(product["platform"])
        elif kind == "service":
            product, entry = next((p, e) for p in products for e in p["items"] if str(e["id"]) == ident)
            if entry["direct_min"] > entry["max"]:
                raise ValueError("This plan is unavailable for individual orders.")
            save(db, user, service=entry["id"])
            show(f"{entry['label']}\n${entry['per_1000']} per 1,000 · {entry['direct_min']}–{entry['max']} units"
                 "\n\nSend the public profile or post link, or /cancel.",
                 [[button("⬅ Back", "product:" + digest(product["name"]))]])
            return True
        else:
            raise ValueError("Please refresh the catalogue.")
        rows = [[b] for b in buttons[offset:offset+10]]
        nav = [button(label, f"{kind}:{ident}:{index//10}") for label, index in
               (("Previous", offset-10), ("Next", offset+10)) if 0 <= index < len(buttons)]
        if nav:
            rows.append(nav)
        show(title if rows else "No plans available for individual orders.", rows + [[button("⬅ Back", back)]])
    except (StopIteration, IndexError):
        show("This selection has changed.", [home])
    except ValueError as exc:
        show(str(exc), [home])
    except (boost.ProviderError, shkeeper_api.ShkeeperError, OSError):
        logging.exception("Boost checkout unavailable")
        show("Service temporarily unavailable. Contact support if you already paid.", [home, footer])
    return True
