import json
import logging
import traceback

import httpx
import pytest
from fastapi.testclient import TestClient

from app import safe_http
from app.config import Settings
from app.crm import Bitrix24CRM, CRMError, SafeCRM, WebhookCRM
from app.main import create_app
from app.notifier import TelegramNotifier
from app.ratelimit import RateLimiter
from app.telegram_channel import TelegramChannelClient
from app.tools import ClinicTools
from app.whatsapp import GreenApiClient

from .conftest import NOW

TOKEN = "123456:SECRET-BOT-TOKEN"


class EchoAgent:
    def reply(self, chat_id, text):
        return f"echo: {text}"


class FakeSender:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text))


def make_app(db, clinic, **settings):
    senders = {name: FakeSender() for name in ("greenapi", "meta", "telegram", "instagram")}
    app = create_app(
        Settings(**settings), db=db, agent=EchoAgent(), clinic=clinic,
        greenapi_sender=senders["greenapi"], meta_sender=senders["meta"],
        telegram_sender=senders["telegram"], instagram_sender=senders["instagram"],
    )
    return TestClient(app), senders


def greenapi(text="Hi", id_message="G1", chat_id="77011234567@c.us"):
    return {
        "typeWebhook": "incomingMessageReceived", "idMessage": id_message,
        "senderData": {"chatId": chat_id, "senderName": "A"},
        "messageData": {"typeMessage": "textMessage", "textMessageData": {"textMessage": text}},
    }


def meta_payload():
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "messages": [{"id": "wamid.1", "from": "77011234567", "type": "text", "text": {"body": "Hi"}}],
    }}]}]}


def instagram_payload():
    return {"object": "instagram", "entry": [{"id": "1784", "messaging": [{
        "sender": {"id": "555"}, "recipient": {"id": "1784"}, "message": {"mid": "m1", "text": "Hi"},
    }]}]}


def telegram_payload(update_id=1, text="Hi"):
    user = {"id": 42, "is_bot": False, "first_name": "A"}
    return {"update_id": update_id, "message": {
        "message_id": update_id, "from": user, "chat": {"id": 42, "type": "private"}, "text": text,
    }}


WEBHOOKS = [
    ("/webhook/greenapi", greenapi(), "greenapi", "GREENAPI_WEBHOOK_TOKEN"),
    ("/webhook/meta", meta_payload(), "meta", "META_APP_SECRET"),
    ("/webhook/instagram", instagram_payload(), "instagram", "INSTAGRAM_APP_SECRET"),
    ("/webhook/telegram", telegram_payload(), "telegram", "TELEGRAM_WEBHOOK_SECRET"),
]


# 1. Webhooks without a secret are closed.

@pytest.mark.parametrize("path, payload, sender, setting", WEBHOOKS)
def test_webhook_without_secret_rejects_everything(db, clinic, path, payload, sender, setting):
    client, senders = make_app(db, clinic)
    response = client.post(path, json=payload)
    assert response.status_code == 503
    assert setting in response.json()["detail"]
    assert senders[sender].sent == []
    assert db.get_client("ig:555") is None and db.get_client("tg:42") is None


@pytest.mark.parametrize("path, payload, sender, setting", WEBHOOKS)
def test_insecure_mode_must_be_switched_on_explicitly(db, clinic, path, payload, sender, setting):
    client, senders = make_app(db, clinic, allow_insecure_webhooks=True)
    assert client.post(path, json=payload).status_code == 200
    assert len(senders[sender].sent) == 1


def test_insecure_flag_is_read_from_env(monkeypatch):
    from app.config import get_settings

    monkeypatch.delenv("ALLOW_INSECURE_WEBHOOKS", raising=False)
    assert get_settings().allow_insecure_webhooks is False
    for value, expected in [("1", True), ("true", True), ("yes", True), ("0", False), ("no", False)]:
        monkeypatch.setenv("ALLOW_INSECURE_WEBHOOKS", value)
        assert get_settings().allow_insecure_webhooks is expected


# 2. Errors never carry the URL, so tokens in it stay out of the logs.

def fail_with(status=None, error=None):
    def post(url, **kwargs):
        if error:
            raise error("connection failed", request=httpx.Request("POST", url))
        return httpx.Response(status, request=httpx.Request("POST", url))
    return post


@pytest.mark.parametrize("failure", [
    fail_with(status=401), fail_with(status=500), fail_with(error=httpx.ConnectError), fail_with(error=httpx.ReadTimeout),
])
def test_channel_clients_raise_errors_without_token(monkeypatch, failure):
    monkeypatch.setattr(httpx, "post", failure)
    clients = [
        (GreenApiClient("https://api.green-api.com", "1101", TOKEN), "77011234567@c.us"),
        (TelegramChannelClient(TOKEN), "tg:42"),
    ]
    for client, chat_id in clients:
        with pytest.raises(safe_http.APIError) as caught:
            client.send_message(chat_id, "Hi")
        logged = "".join(traceback.format_exception(caught.value))
        assert TOKEN not in logged


def test_failed_alert_logs_no_token(monkeypatch, caplog):
    monkeypatch.setattr(httpx, "post", fail_with(status=401))
    with caplog.at_level(logging.DEBUG):
        TelegramNotifier(TOKEN, "-100").send("New booking")
    assert "Telegram alerts: HTTP 401" in caplog.text
    assert TOKEN not in caplog.text


def test_failed_reply_in_webhook_logs_no_token(db, clinic, monkeypatch, caplog):
    monkeypatch.setattr(httpx, "post", fail_with(status=403))
    app = create_app(
        Settings(greenapi_webhook_token="hook"), db=db, agent=EchoAgent(), clinic=clinic,
        greenapi_sender=GreenApiClient("https://api.green-api.com", "1101", TOKEN),
        meta_sender=FakeSender(), telegram_sender=FakeSender(), instagram_sender=FakeSender(),
    )
    with caplog.at_level(logging.DEBUG):
        TestClient(app).post("/webhook/greenapi", json=greenapi(), headers={"Authorization": "Bearer hook"})
    assert "GREEN-API: HTTP 403" in caplog.text
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("handler", [
    lambda request: httpx.Response(502, text="Bad gateway"),
    lambda request: httpx.Response(401, json={"result": True}),
])
def test_bitrix24_errors_hide_webhook_secret(handler, caplog):
    secret_url = "https://clinic.bitrix24.kz/rest/1/very-secret-code"
    crm = SafeCRM(Bitrix24CRM(secret_url, http=httpx.Client(transport=httpx.MockTransport(handler))))
    with caplog.at_level(logging.DEBUG):
        assert crm.find_contact_by_phone("+77011234567") is None
    assert "very-secret-code" not in caplog.text and "Bitrix24" in caplog.text


def test_bitrix24_connection_error_hides_webhook_secret():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    crm = Bitrix24CRM("https://clinic.bitrix24.kz/rest/1/very-secret-code",
                      http=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(CRMError) as caught:
        crm.find_contact_by_phone("+77011234567")
    assert "very-secret-code" not in str(caught.value)


def test_crm_webhook_errors_hide_url():
    crm = WebhookCRM("https://n8n.example/webhook/secret-path",
                     "s", http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    with pytest.raises(safe_http.APIError) as caught:
        crm.send_event("handoff", {})
    assert "secret-path" not in str(caught.value)


# 3. One chat cannot take the whole schedule or flood the bot.

def book(tools, time, date="2026-12-17"):
    return json.loads(tools.run("book_appointment", json.dumps(
        dict(service_id="consultation", date=date, time=time, patient_name="Aliya"))))


def test_upcoming_bookings_are_limited_per_chat(clinic, db, notifier):
    tools = ClinicTools(clinic, db, notifier, "77011234567@c.us", NOW)
    booked = [book(tools, t) for t in ("10:00", "11:00", "12:00")]
    assert all(r["ok"] for r in booked)

    fourth = book(tools, "13:00")
    assert fourth["ok"] is False and "3 upcoming appointments" in fourth["error"]
    assert len(db.appointments_for_chat("77011234567@c.us", after=NOW)) == 3
    assert sum("New booking" in s for s in notifier.sent) == 3

    other = ClinicTools(clinic, db, notifier, "77019998877@c.us", NOW)
    assert book(other, "13:00")["ok"]

    cancelled = json.loads(tools.run("cancel_appointment", json.dumps({"appointment_id": booked[0]["appointment_id"]})))
    assert cancelled["ok"]
    assert book(tools, "14:00")["ok"]


def test_booking_limit_comes_from_clinic_file(db, notifier):
    from app.clinic import Clinic

    from .conftest import ROOT

    data = json.loads((ROOT / "data" / "clinic_en.json").read_text(encoding="utf-8"))
    data["max_upcoming_bookings"] = 1
    tools = ClinicTools(Clinic(data), db, notifier, "77011234567@c.us", NOW)
    assert book(tools, "10:00")["ok"]
    assert "1 upcoming appointments" in book(tools, "11:00")["error"]


def test_rate_limiter_sliding_window():
    now = [0.0]
    limiter = RateLimiter(limit=2, window=60, clock=lambda: now[0])
    assert limiter.allow("a") and limiter.allow("a")
    assert not limiter.allow("a")
    assert limiter.allow("b")
    now[0] = 59.9
    assert not limiter.allow("a")
    now[0] = 60.0
    assert limiter.allow("a")
    assert RateLimiter(limit=0, window=60).allow("a")


def test_rate_limiter_forgets_idle_chats(monkeypatch):
    import app.ratelimit as ratelimit

    monkeypatch.setattr(ratelimit, "MAX_TRACKED_CHATS", 3)
    now = [0.0]
    limiter = RateLimiter(limit=1, window=10, clock=lambda: now[0])
    for key in "abcd":
        limiter.allow(key)
    now[0] = 100.0
    limiter.allow("e")
    assert set(limiter._hits) == {"e"}


def test_webhook_drops_messages_over_the_rate_limit(db, clinic):
    client, senders = make_app(db, clinic, telegram_webhook_secret="s", rate_limit_messages=2)
    headers = {"X-Telegram-Bot-Api-Secret-Token": "s"}
    for update_id in range(1, 6):
        assert client.post("/webhook/telegram", json=telegram_payload(update_id, f"msg {update_id}"),
                           headers=headers).status_code == 200
    assert [text for _, text in senders["telegram"].sent] == ["echo: msg 1", "echo: msg 2"]
