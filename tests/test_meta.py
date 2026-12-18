import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.meta import parse_incoming

SECRET = "app-secret"


def meta_webhook(text="Hi", message_id="wamid.1", sender="77011234567"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "123",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "contacts": [{"wa_id": sender, "profile": {"name": "Aliya"}}],
                    "messages": [{"id": message_id, "from": sender, "type": "text", "text": {"body": text}}],
                },
            }],
        }],
    }


def signed(payload: dict, secret: str = SECRET) -> tuple[bytes, dict]:
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": signature, "Content-Type": "application/json"}


class EchoAgent:
    def reply(self, chat_id, text):
        return f"echo: {text}"


class FakeSender:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


def make_client(db):
    sender = FakeSender()
    settings = Settings(meta_app_secret=SECRET, meta_verify_token="verify-me")
    app = create_app(settings, db=db, agent=EchoAgent(), greenapi_sender=FakeSender(), meta_sender=sender)
    return TestClient(app), sender


def test_verification_handshake(db):
    client, _ = make_client(db)
    ok = client.get("/webhook/meta", params={
        "hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "12345",
    })
    assert ok.status_code == 200 and ok.text == "12345"
    bad = client.get("/webhook/meta", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345",
    })
    assert bad.status_code == 403


def test_rejects_bad_signature(db):
    client, sender = make_client(db)
    body, headers = signed(meta_webhook(), secret="other")
    assert client.post("/webhook/meta", content=body, headers=headers).status_code == 401
    assert client.post("/webhook/meta", json=meta_webhook()).status_code == 401
    assert sender.sent == []


def test_replies_once_even_if_webhook_is_retried(db):
    client, sender = make_client(db)
    body, headers = signed(meta_webhook("Hello"))
    for _ in range(3):
        assert client.post("/webhook/meta", content=body, headers=headers).status_code == 200
    assert sender.sent == [("77011234567", "echo: Hello")]


def test_ignores_statuses_and_non_text():
    status = meta_webhook()
    status["entry"][0]["changes"][0]["value"] = {"statuses": [{"id": "wamid.1", "status": "delivered"}]}
    assert parse_incoming(status) == []

    image = meta_webhook()
    image["entry"][0]["changes"][0]["value"]["messages"][0] = {"id": "wamid.2", "from": "7701", "type": "image"}
    assert parse_incoming(image) == []

    assert parse_incoming({"object": "page"}) == []


def test_parses_sender_name():
    message = parse_incoming(meta_webhook("price?"))[0]
    assert message.chat_id == "77011234567" and message.sender_name == "Aliya" and message.text == "price?"
