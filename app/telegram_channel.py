import hmac
import re
from dataclasses import dataclass

from . import safe_http

PREFIX = "tg:"

TEXT = "text"
START = "start"
CONTACT = "contact"
FOREIGN_CONTACT = "foreign_contact"


def share_phone_keyboard(button_text: str) -> dict:
    return {
        "keyboard": [[{"text": button_text, "request_contact": True}]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


SHARE_PHONE_KEYBOARD = share_phone_keyboard("Share phone number")
REMOVE_KEYBOARD = {"remove_keyboard": True}


@dataclass
class TelegramMessage:
    update_id: int
    chat_id: str
    kind: str
    name: str = ""
    username: str = ""
    text: str = ""
    phone: str = ""


def parse_update(payload: dict) -> TelegramMessage | None:
    update_id = payload.get("update_id")
    message = payload.get("message")
    if not isinstance(update_id, int) or not isinstance(message, dict):
        return None
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    if chat.get("type") != "private" or sender.get("is_bot") or not sender.get("id"):
        return None
    if chat.get("id") != sender["id"]:
        return None

    base = dict(
        update_id=update_id,
        chat_id=f"{PREFIX}{sender['id']}",
        name=" ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])),
        username=sender.get("username", ""),
    )

    contact = message.get("contact")
    if isinstance(contact, dict):
        digits = re.sub(r"\D", "", str(contact.get("phone_number", "")))
        if contact.get("user_id") != sender["id"] or not 10 <= len(digits) <= 15:
            return TelegramMessage(kind=FOREIGN_CONTACT, **base)
        return TelegramMessage(kind=CONTACT, phone=f"+{digits}", **base)

    text = message.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    if text.strip().split()[0].split("@")[0] == "/start":
        return TelegramMessage(kind=START, **base)
    return TelegramMessage(kind=TEXT, text=text, **base)


def is_authorized(header_value: str | None, secret: str) -> bool:
    if not secret:
        return True
    return hmac.compare_digest((header_value or "").encode(), secret.encode())


class TelegramChannelClient:
    def __init__(self, bot_token: str):
        self._url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    def send_message(self, chat_id: str, text: str, reply_markup: dict | None = None) -> None:
        body = {"chat_id": chat_id.removeprefix(PREFIX), "text": text[:4096]}
        if reply_markup:
            body["reply_markup"] = reply_markup
        safe_http.post("Telegram", self._url, json=body, timeout=30)
