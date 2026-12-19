import hmac
from dataclasses import dataclass

from . import safe_http


@dataclass
class IncomingMessage:
    id_message: str
    chat_id: str
    sender_name: str
    text: str


def parse_incoming(payload: dict) -> IncomingMessage | None:
    if payload.get("typeWebhook") != "incomingMessageReceived":
        return None
    sender = payload.get("senderData") or {}
    chat_id = sender.get("chatId", "")
    if not chat_id.endswith("@c.us"):
        return None

    data = payload.get("messageData") or {}
    kind = data.get("typeMessage")
    if kind == "textMessage":
        text = (data.get("textMessageData") or {}).get("textMessage", "")
    elif kind == "extendedTextMessage":
        text = (data.get("extendedTextMessageData") or {}).get("text", "")
    else:
        return None

    if not text.strip() or not payload.get("idMessage"):
        return None
    return IncomingMessage(
        id_message=payload["idMessage"],
        chat_id=chat_id,
        sender_name=sender.get("senderName", ""),
        text=text,
    )


def is_authorized(header_value: str | None, webhook_token: str) -> bool:
    if not webhook_token:
        return True
    expected = webhook_token if webhook_token.startswith(("Bearer ", "Basic ")) else f"Bearer {webhook_token}"
    return hmac.compare_digest((header_value or "").encode(), expected.encode())


class GreenApiClient:
    def __init__(self, api_url: str, instance_id: str, token: str):
        self._url = f"{api_url}/waInstance{instance_id}/sendMessage/{token}"

    def send_message(self, chat_id: str, text: str) -> None:
        safe_http.post("GREEN-API", self._url, json={"chatId": chat_id, "message": text}, timeout=30)
