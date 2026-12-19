import hashlib
import hmac

from . import safe_http
from .whatsapp import IncomingMessage


def parse_incoming(payload: dict) -> list[IncomingMessage]:
    if payload.get("object") != "whatsapp_business_account":
        return []
    messages = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            names = {
                c.get("wa_id"): (c.get("profile") or {}).get("name", "")
                for c in value.get("contacts") or []
            }
            for item in value.get("messages") or []:
                if item.get("type") != "text":
                    continue
                text = (item.get("text") or {}).get("body", "")
                sender = item.get("from", "")
                if not text.strip() or not sender or not item.get("id"):
                    continue
                messages.append(IncomingMessage(
                    id_message=item["id"],
                    chat_id=sender,
                    sender_name=names.get(sender, ""),
                    text=text,
                ))
    return messages


def verify_signature(body: bytes, header_value: str | None, app_secret: str) -> bool:
    if not app_secret:
        return True
    expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest((header_value or "").encode(), expected.encode())


def verify_webhook(mode: str, token: str, challenge: str, verify_token: str) -> str | None:
    if mode != "subscribe" or not verify_token:
        return None
    if not hmac.compare_digest(token.encode(), verify_token.encode()):
        return None
    return challenge


class MetaClient:
    def __init__(self, access_token: str, phone_number_id: str, graph_version: str = "v23.0"):
        self._url = f"https://graph.facebook.com/{graph_version}/{phone_number_id}/messages"
        self._headers = {"Authorization": f"Bearer {access_token}"}

    def send_message(self, chat_id: str, text: str) -> None:
        safe_http.post(
            "WhatsApp Cloud API",
            self._url,
            headers=self._headers,
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": chat_id.split("@")[0],
                "type": "text",
                "text": {"body": text[:4096]},
            },
            timeout=30,
        )
