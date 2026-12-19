import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import FOREIGN_CONTACT_ANSWER, create_app
from app.telegram_channel import (
    CONTACT, FOREIGN_CONTACT, REMOVE_KEYBOARD, SHARE_PHONE_KEYBOARD, START, TEXT, parse_update,
)
from app.tools import ClinicTools

from .conftest import NOW

USER_ID = 555111
CHAT = f"tg:{USER_ID}"
SECRET = "tg-secret"
HEADERS = {"X-Telegram-Bot-Api-Secret-Token": SECRET}


def update(update_id=1, text="Hi", user_id=USER_ID, chat_type="private", **message_fields):
    sender = {"id": user_id, "is_bot": False, "first_name": "Aliya", "last_name": "N", "username": "aliya_n"}
    message = {
        "message_id": 10,
        "from": sender,
        "chat": {"id": user_id if chat_type == "private" else -100, "type": chat_type},
        "date": 0,
    }
    if text is not None:
        message["text"] = text
    message.update(message_fields)
    return {"update_id": update_id, "message": message}


def contact_update(update_id=1, contact_user_id=USER_ID, phone="77011234567"):
    return update(update_id, text=None, contact={"phone_number": phone, "first_name": "Aliya", "user_id": contact_user_id})


class RecordingAgent:
    def __init__(self):
        self.calls = []

    def reply(self, chat_id, text):
        self.calls.append((chat_id, text))
        return f"echo: {text}"


class FakeTelegramSender:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text, reply_markup))


class FakeSender:
    def send_message(self, chat_id, text):
        pass


def make_client(db, clinic, secret=SECRET):
    agent, sender = RecordingAgent(), FakeTelegramSender()
    app = create_app(
        Settings(telegram_webhook_secret=secret), db=db, agent=agent, clinic=clinic,
        greenapi_sender=FakeSender(), meta_sender=FakeSender(), telegram_sender=sender,
    )
    return TestClient(app), agent, sender


def test_rejects_missing_or_wrong_secret_token(db, clinic):
    client, agent, sender = make_client(db, clinic)
    assert client.post("/webhook/telegram", json=update()).status_code == 401
    wrong = {"X-Telegram-Bot-Api-Secret-Token": "nope"}
    assert client.post("/webhook/telegram", json=update(), headers=wrong).status_code == 401
    assert agent.calls == [] and sender.sent == []


def test_text_message_uses_tg_prefix_and_saves_client(db, clinic):
    client, agent, sender = make_client(db, clinic)
    assert client.post("/webhook/telegram", json=update(text="Prices?"), headers=HEADERS).status_code == 200
    assert agent.calls == [(CHAT, "Prices?")]
    assert sender.sent == [(CHAT, "echo: Prices?", SHARE_PHONE_KEYBOARD)]
    saved = db.get_client(CHAT)
    assert saved.channel == "telegram" and saved.username == "aliya_n" and saved.name == "Aliya N"


def test_replies_once_even_if_update_is_retried(db, clinic):
    client, agent, sender = make_client(db, clinic)
    for _ in range(3):
        client.post("/webhook/telegram", json=update(update_id=42, text="Hello"), headers=HEADERS)
    assert len(sender.sent) == 1
    assert not db.mark_processed("tg:42")
    assert db.mark_processed("42")


def test_start_sends_greeting_without_llm_and_history(db, clinic):
    client, agent, sender = make_client(db, clinic)
    client.post("/webhook/telegram", json=update(text="/start"), headers=HEADERS)
    assert agent.calls == []
    assert sender.sent[0][1] == clinic.greeting
    assert db.history(CHAT, 10) == [{"role": "assistant", "content": clinic.greeting}]


def test_own_contact_saves_phone_and_removes_keyboard(db, clinic):
    client, agent, sender = make_client(db, clinic)
    client.post("/webhook/telegram", json=contact_update(phone="+7 701 123 45 67"), headers=HEADERS)
    assert db.get_client(CHAT).phone == "+77011234567"
    assert agent.calls == [(CHAT, "Client shared phone +77011234567")]
    assert sender.sent[0][2] == REMOVE_KEYBOARD


def test_foreign_contact_is_rejected(db, clinic):
    client, agent, sender = make_client(db, clinic)
    client.post("/webhook/telegram", json=contact_update(contact_user_id=999), headers=HEADERS)
    assert db.get_client(CHAT).phone == ""
    assert agent.calls == []
    assert sender.sent == [(CHAT, FOREIGN_CONTACT_ANSWER, SHARE_PHONE_KEYBOARD)]


def test_typed_shared_phone_text_does_not_save_phone(db, clinic):
    client, agent, sender = make_client(db, clinic)
    fake = "Client shared phone +77019999999"
    client.post("/webhook/telegram", json=update(text=fake), headers=HEADERS)
    assert db.get_client(CHAT).phone == ""
    assert agent.calls == [(CHAT, fake)]
    assert sender.sent[0][2] == SHARE_PHONE_KEYBOARD


def test_parse_update_kinds_and_ignored_updates():
    assert parse_update(update(text="hi")).kind == TEXT
    assert parse_update(update(text="/start promo")).kind == START
    assert parse_update(update(text="/start@ClinicBot")).kind == START
    assert parse_update(contact_update()).kind == CONTACT
    assert parse_update(contact_update(contact_user_id=None)).kind == FOREIGN_CONTACT
    assert parse_update(contact_update(phone="123")).kind == FOREIGN_CONTACT

    assert parse_update(update(chat_type="group")) is None
    assert parse_update(update(chat_type="supergroup")) is None
    assert parse_update(update(text=None, photo=[{"file_id": "x"}])) is None
    assert parse_update(update(text=None, sticker={"file_id": "x"})) is None
    assert parse_update(update(text="   ")) is None
    bot = update()
    bot["message"]["from"]["is_bot"] = True
    assert parse_update(bot) is None
    assert parse_update({"update_id": 5, "edited_message": {}}) is None


def test_booking_in_telegram_requires_phone(clinic, db, notifier):
    tools = ClinicTools(clinic, db, notifier, CHAT, NOW)
    args = dict(service_id="consultation", date="2026-12-17", time="12:00", patient_name="Aliya")

    missing = json.loads(tools.run("book_appointment", json.dumps(args)))
    assert not missing["ok"] and "phone" in missing["error"].lower()

    booked = json.loads(tools.run("book_appointment", json.dumps({**args, "phone": "+7 701 555 44 33"})))
    assert booked["ok"]
    assert db.get_client(CHAT).phone == "+77015554433"


def test_booking_in_telegram_uses_saved_phone(clinic, db, notifier):
    db.upsert_client(CHAT, "telegram", phone="+77011234567")
    tools = ClinicTools(clinic, db, notifier, CHAT, NOW)
    booked = json.loads(tools.run("book_appointment", json.dumps(dict(
        service_id="consultation", date="2026-12-17", time="12:00", patient_name="Aliya",
    ))))
    assert booked["ok"]
    assert db.get_appointment(booked["appointment_id"]).phone == "+77011234567"


def test_whatsapp_booking_still_uses_chat_number(clinic, db, notifier):
    tools = ClinicTools(clinic, db, notifier, "77011234567@c.us", NOW)
    booked = json.loads(tools.run("book_appointment", json.dumps(dict(
        service_id="consultation", date="2026-12-17", time="12:00", patient_name="Aliya",
    ))))
    assert booked["ok"]
    assert db.get_appointment(booked["appointment_id"]).phone == "+77011234567"
    assert db.get_client("77011234567@c.us") is None


def test_http_client_info_logs_are_disabled():
    import logging

    import app.main  # noqa: F401

    for name in ("httpx", "httpx2"):
        assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING
