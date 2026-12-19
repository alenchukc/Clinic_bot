from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.whatsapp import parse_incoming


def text_webhook(text="Hi", id_message="MSG1", chat_id="77011234567@c.us"):
    return {
        "typeWebhook": "incomingMessageReceived",
        "idMessage": id_message,
        "senderData": {"chatId": chat_id, "sender": chat_id, "senderName": "Aliya"},
        "messageData": {"typeMessage": "textMessage", "textMessageData": {"textMessage": text}},
    }


class EchoAgent:
    def reply(self, chat_id, text):
        return f"echo: {text}"


class FakeSender:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


def make_client(db, token="secret", **settings):
    sender = FakeSender()
    app = create_app(
        Settings(greenapi_webhook_token=token, **settings), db=db, agent=EchoAgent(), greenapi_sender=sender
    )
    return TestClient(app), sender


def test_rejects_requests_without_token(db):
    client, sender = make_client(db)
    assert client.post("/webhook/greenapi", json=text_webhook()).status_code == 401
    bad = client.post("/webhook/greenapi", json=text_webhook(), headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401
    assert sender.sent == []


def test_replies_once_even_if_webhook_is_retried(db):
    client, sender = make_client(db)
    headers = {"Authorization": "Bearer secret"}
    for _ in range(3):
        assert client.post("/webhook/greenapi", json=text_webhook("Hello"), headers=headers).status_code == 200
    assert sender.sent == [("77011234567@c.us", "echo: Hello")]


def test_ignores_groups_and_non_text(db):
    client, sender = make_client(db)
    headers = {"Authorization": "Bearer secret"}
    assert client.post("/webhook/greenapi", json=text_webhook(chat_id="120363@g.us"), headers=headers).status_code == 200
    voice = text_webhook(id_message="MSG2")
    voice["messageData"] = {"typeMessage": "audioMessage"}
    assert client.post("/webhook/greenapi", json=voice, headers=headers).status_code == 200
    client.post("/webhook/greenapi", json={"typeWebhook": "stateInstanceChanged"}, headers=headers)
    assert sender.sent == []


def test_parses_extended_text_message():
    payload = text_webhook()
    payload["messageData"] = {"typeMessage": "extendedTextMessage", "extendedTextMessageData": {"text": "link?"}}
    assert parse_incoming(payload).text == "link?"


def test_health(db):
    client, _ = make_client(db)
    assert client.get("/health").json() == {"status": "ok"}
