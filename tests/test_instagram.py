import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.instagram import MAX_BYTES, InstagramClient, parse_incoming, split_text
from app.main import create_app

SECRET = "ig-app-secret"
ACCOUNT_ID = "17841400000000000"
USER = "1234567890"


def ig_webhook(text="Hi", mid="m_1", sender=USER, **message_fields):
    message = {"mid": mid, **message_fields}
    if text is not None:
        message["text"] = text
    return {
        "object": "instagram",
        "entry": [{
            "id": ACCOUNT_ID,
            "time": 1700000000,
            "messaging": [{
                "sender": {"id": sender},
                "recipient": {"id": ACCOUNT_ID},
                "timestamp": 1700000000000,
                "message": message,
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

    def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text))


def make_client(db, clinic):
    sender = FakeSender()
    settings = Settings(instagram_app_secret=SECRET, instagram_verify_token="ig-verify")
    app = create_app(
        settings, db=db, agent=EchoAgent(), clinic=clinic, greenapi_sender=FakeSender(),
        meta_sender=FakeSender(), telegram_sender=FakeSender(), instagram_sender=sender,
    )
    return TestClient(app), sender


def test_verification_handshake(db, clinic):
    client, _ = make_client(db, clinic)
    params = {"hub.mode": "subscribe", "hub.verify_token": "ig-verify", "hub.challenge": "777"}
    ok = client.get("/webhook/instagram", params=params)
    assert ok.status_code == 200 and ok.text == "777"
    assert client.get("/webhook/instagram", params={**params, "hub.verify_token": "x"}).status_code == 403
    assert client.get("/webhook/instagram", params={**params, "hub.mode": "unsubscribe"}).status_code == 403


def test_rejects_bad_or_missing_signature(db, clinic):
    client, sender = make_client(db, clinic)
    body, headers = signed(ig_webhook(), secret="other-secret")
    assert client.post("/webhook/instagram", content=body, headers=headers).status_code == 401
    assert client.post("/webhook/instagram", json=ig_webhook()).status_code == 401
    assert sender.sent == []


def test_reply_uses_ig_prefix_and_runs_once_per_mid(db, clinic):
    client, sender = make_client(db, clinic)
    body, headers = signed(ig_webhook("Price of cleaning?", mid="m_42"))
    for _ in range(3):
        assert client.post("/webhook/instagram", content=body, headers=headers).status_code == 200
    assert sender.sent == [(f"ig:{USER}", "echo: Price of cleaning?")]
    assert db.get_client(f"ig:{USER}").channel == "instagram"


def test_ignores_echo_non_text_and_own_account():
    assert parse_incoming(ig_webhook(is_echo=True)) == []
    assert parse_incoming(ig_webhook(text=None, attachments=[{"type": "image"}])) == []
    assert parse_incoming(ig_webhook(sender=ACCOUNT_ID)) == []
    assert parse_incoming(ig_webhook(text="  ")) == []
    assert parse_incoming({"object": "page", "entry": []}) == []
    read_event = ig_webhook()
    read_event["entry"][0]["messaging"][0] = {"sender": {"id": USER}, "read": {"mid": "m_1"}}
    assert parse_incoming(read_event) == []


def test_parses_user_message():
    message = parse_incoming(ig_webhook("hello", mid="m_9"))[0]
    assert message.chat_id == f"ig:{USER}" and message.text == "hello" and message.id_message == "m_9"


def test_split_text_by_utf8_bytes_with_russian_text():
    text = "Здравствуйте! Запись на чистку зубов возможна завтра. " * 60
    chunks = split_text(text)
    assert len(chunks) > 1
    assert all(len(c.encode("utf-8")) <= MAX_BYTES for c in chunks)
    assert all(c == c.strip() and c for c in chunks)
    assert " ".join(chunks).split() == text.split()


def test_split_text_without_spaces_keeps_characters_whole():
    text = "я" * 1200
    chunks = split_text(text)
    assert [len(c.encode("utf-8")) for c in chunks] == [1000, 1000, 400]
    assert "".join(chunks) == text
    assert split_text("short") == ["short"]


def test_client_sends_to_account_endpoint(monkeypatch):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, json))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    InstagramClient("token-1", ACCOUNT_ID, "v23.0").send_message(f"ig:{USER}", "Привет! " * 200)

    assert len(calls) == 3
    url, headers, body = calls[0]
    assert url == f"https://graph.facebook.com/v23.0/{ACCOUNT_ID}/messages"
    assert headers == {"Authorization": "Bearer token-1"}
    assert body["recipient"] == {"id": USER}
    assert all(len(c[2]["message"]["text"].encode("utf-8")) <= MAX_BYTES for c in calls)


@pytest.mark.parametrize("host", ["graph.instagram.com", "https://graph.instagram.com/", " graph.instagram.com "])
def test_client_supports_instagram_login_host(monkeypatch, host):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    InstagramClient("token-2", ACCOUNT_ID, "v23.0", host).send_message(f"ig:{USER}", "hi")

    assert calls == [(f"https://graph.instagram.com/v23.0/{ACCOUNT_ID}/messages", {"Authorization": "Bearer token-2"})]


def test_empty_host_falls_back_to_facebook_graph(monkeypatch):
    calls = []
    monkeypatch.setattr(
        httpx, "post",
        lambda url, **kw: calls.append(url) or httpx.Response(200, request=httpx.Request("POST", url)),
    )
    InstagramClient("t", ACCOUNT_ID, "v23.0", "").send_message(f"ig:{USER}", "hi")
    assert calls == [f"https://graph.facebook.com/v23.0/{ACCOUNT_ID}/messages"]


def test_settings_read_graph_host(monkeypatch):
    from app.config import get_settings

    monkeypatch.delenv("INSTAGRAM_GRAPH_HOST", raising=False)
    assert get_settings().instagram_graph_host == "graph.facebook.com"
    monkeypatch.setenv("INSTAGRAM_GRAPH_HOST", "graph.instagram.com")
    assert get_settings().instagram_graph_host == "graph.instagram.com"


def test_get_profile_reads_username_and_name(monkeypatch):
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append((url, headers, params))
        return httpx.Response(200, json={"username": "aliya.smile", "name": " Aliya  N ", "id": USER},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    profile = InstagramClient("token-1", ACCOUNT_ID).get_profile(f"ig:{USER}")
    assert profile == {"username": "aliya.smile", "name": "Aliya N"}
    assert calls == [(f"https://graph.facebook.com/v23.0/{USER}", {"Authorization": "Bearer token-1"},
                      {"fields": "username,name"})]


@pytest.mark.parametrize("response", [
    httpx.Response(400, json={"error": {"message": "no consent"}}),
    httpx.Response(200, json={"username": "bad\"><script>"}),
    httpx.Response(200, text="not json"),
])
def test_get_profile_returns_nothing_on_error_or_bad_username(monkeypatch, response):
    def fake_get(url, **kwargs):
        response.request = httpx.Request("GET", url)
        return response

    monkeypatch.setattr(httpx, "get", fake_get)
    assert InstagramClient("t", ACCOUNT_ID).get_profile(USER) == {}


def test_webhook_stores_instagram_profile_once(db, clinic):
    sender, lookups = FakeSender(), []

    def profile(chat_id):
        lookups.append(chat_id)
        return {"username": "aliya.smile", "name": "Aliya"}

    settings = Settings(instagram_app_secret=SECRET)
    app = create_app(
        settings, db=db, agent=EchoAgent(), clinic=clinic, greenapi_sender=FakeSender(),
        meta_sender=FakeSender(), telegram_sender=FakeSender(), instagram_sender=sender,
        instagram_profile=profile,
    )
    client = TestClient(app)
    for mid in ("m_1", "m_2"):
        body, headers = signed(ig_webhook(mid=mid))
        assert client.post("/webhook/instagram", content=body, headers=headers).status_code == 200
    assert lookups == [f"ig:{USER}"]
    stored = db.get_client(f"ig:{USER}")
    assert stored.username == "aliya.smile" and stored.name == "Aliya"
