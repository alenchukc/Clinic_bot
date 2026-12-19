import logging

from . import safe_http

log = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str):
        self._token = bot_token
        self._chat_id = chat_id

    @property
    def enabled(self) -> bool:
        return bool(self._token and self._chat_id)

    def send(self, text: str) -> None:
        """Send an alert. The text is Telegram HTML: escape every value that comes from outside."""
        if not self.enabled:
            log.info("Telegram not configured, alert skipped:\n%s", text)
            return
        try:
            safe_http.post(
                "Telegram alerts",
                f"https://api.telegram.org/bot{self._token}/sendMessage",
                json={
                    "chat_id": self._chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                },
                timeout=15,
            )
        except safe_http.APIError as error:
            log.error("Telegram alert failed: %s", error)
