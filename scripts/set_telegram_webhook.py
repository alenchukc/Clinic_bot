import re
import sys

import httpx

from app.config import get_settings

USAGE = "Usage: python -m scripts.set_telegram_webhook https://<your-domain>/webhook/telegram"


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].startswith("https://"):
        raise SystemExit(USAGE)
    settings = get_settings()
    token = settings.telegram_client_token
    secret = settings.telegram_webhook_secret
    if not token:
        raise SystemExit("Set TELEGRAM_CLIENT_BOT_TOKEN or TELEGRAM_BOT_TOKEN in .env first.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
        raise SystemExit("Set TELEGRAM_WEBHOOK_SECRET in .env: 1-256 characters, only A-Z, a-z, 0-9, _ and -.")

    response = httpx.post(
        f"https://api.telegram.org/bot{token}/setWebhook",
        json={
            "url": sys.argv[1],
            "secret_token": secret,
            "allowed_updates": ["message"],
            "drop_pending_updates": True,
        },
        timeout=30,
    )
    print(response.json())


if __name__ == "__main__":
    main()
