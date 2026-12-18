import logging

import httpx

log = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str):
        self._token = bot_token
        self._chat_id = chat_id

    @property
    def enabled(self) -> bool:
        return bool(self._token and self._chat_id)

    def send(self, text: str) -> None:
        if not self.enabled:
            log.info("Telegram not configured, alert skipped:\n%s", text)
            return
        try:
            httpx.post(
                f"https://api.telegram.org/bot{self._token}/sendMessage",
                json={"chat_id": self._chat_id, "text": text},
                timeout=15,
            ).raise_for_status()
        except httpx.HTTPError:
            log.exception("Telegram alert failed")
