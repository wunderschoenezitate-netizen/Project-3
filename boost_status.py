"""Shared read-only order tracking for both Telegram bots."""
import boost

STATUS_LINES = {
    "NEW": "Creating the invoice.", "FAILED": "The invoice could not be created. Please place a new order.",
    "PENDING": "Waiting for your payment.", "PARTIAL": "Part of your payment arrived. Send the missing amount to the same address.",
    "PAID": "Payment received, your order is being started.", "SUBMITTING": "Payment received, your order is being started.",
    "SUBMITTED": "Your order has started.", "SUBMIT_FAILED": "We are checking your order and will get back to you here.",
    "CHECK": "We are checking your order and will get back to you here.", "REVIEW": "Your payment needs a check. Write here and include the order number.",
    "CLOSED": "This order was handled by support.",
}

def status_text(order):
    lines = [f"Order {order['order_id']}", f"{order['label']} x {order['quantity']}, ${order['usd']}",
             STATUS_LINES.get(order["status"], order["status"])]
    if order["status"] == "SUBMITTED":
        lines.append(f"Delivery: {order['provider_status'] or 'Pending'}" + (f", {order['remains']} remaining" if order["remains"] else ""))
    return "\n".join(lines)


def group_text(grp, lines):
    head = {"PENDING": "Waiting for your payment.", "PARTIAL": "Part of your payment arrived. Send the missing amount to the same address.",
            "REVIEW": "Your payment needs a check. Write here and include the order number.", "FAILED": "The invoice could not be created.",
            "CLOSED": "This order was handled by support.", "PAID": "Payment received."}.get(grp["status"], grp["status"])
    out = [f"Order {grp['group_id']}", f"{len(lines)} item(s), ${grp['usd']}", head]
    for line in lines:
        state = ((line["provider_status"] or "Pending") + (f", {line['remains']} remaining" if line["remains"] else "")
                 if line["status"] == "SUBMITTED" else STATUS_LINES.get(line["status"], line["status"]))
        out.append(f"- {line['label']} x {line['quantity']}: {state}")
    return "\n".join(out)


def lookup_status(db, arg, command):
    number = arg.strip().upper()
    if boost.BG_RE.fullmatch(number):
        group = boost.group(db, number)
        if group:
            return group_text(group, boost.group_lines(db, number))
    elif boost.BO_RE.fullmatch(number):
        order = boost.order(db, number)
        if order:
            return status_text(order)
    return f"Send {command} followed by your order number, like {command} BO-0123456789ABCDEF."
