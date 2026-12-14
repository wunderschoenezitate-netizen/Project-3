# AdeleAI native Telegram shop

Apply to Project-3 at d333b945. Copy telegram_shop.py first and bot.py second into the existing checkout, or apply native.patch once using git apply. Keep the existing web callback and fulfillment services running. No new dependencies. The main bot needs the same DATABASE_PATH, BOOST_API_KEY, BOOST_MIN_USD, BOOST_BALANCE_RESERVE, SHKEEPER_URL, SHKEEPER_API_KEY and coin settings as the storefront.

From the project directory, run python3 -m py_compile bot.py telegram_shop.py and restart the main bot service (default systemctl restart adele-bot). Send /start and /social in a private chat. Old inline messages remain unchanged.

The grid follows boost.products and the existing ten-minute provider cache. Refresh redraws the catalogue. Individual purchases use the direct minimum. The web cart stays separate. Drafts expire after 15 minutes. Use /cancel to clear a draft. Five invoice attempts per user per ten minutes are allowed. The tracking button accepts BO- and BG- numbers.

## Custom icons

In the main admin chat send /setemoji to list keys. Send /setemoji plan_30 then one Telegram custom emoji within five minutes. Alternatively put the emoji after the key in the same message. Use /setemoji plan_30 reset to restore the default. Telegram requires eligible bot ownership for custom emoji. Send /start to refresh the reply keyboard.

- plan_30, plan_90 and plan_365 affect both the subscription message and its buttons. trial changes the trial button.
- tiktok, instagram, youtube, telegram and other change platform icons. Supply your own Telegram brand emojis.
- category, refresh, back, invoice and support change shop navigation and messages.
- stars, wallet and coin keys such as btc and eth-usdt change payment buttons.
- lock, unlock, free, lightning, news and choose change welcome text.
- subscription, status, referral, info, boost and support change the main keyboard.
- success, commission, gift and post affect matching message symbols.

Verify with a staging account before taking live payments. A Telegram 400 error on decorated messages triggers a retry with default icons.
