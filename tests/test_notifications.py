import json

from app.agent import ClinicAgent
from app.tools import ClinicTools

from .conftest import NOW

BOOKING = dict(service_id="consultation", date="2026-12-17", time="12:00", patient_name="Aliya")


def run(tools, name, **args):
    return json.loads(tools.run(name, json.dumps(args)))


def test_whatsapp_alert_has_channel_and_number(clinic, db, notifier):
    tools = ClinicTools(clinic, db, notifier, "77011234567@c.us", NOW)
    run(tools, "book_appointment", **BOOKING)
    assert "Channel: WhatsApp\nContact: +77011234567" in notifier.sent[-1]


def test_meta_whatsapp_chat_id_is_also_whatsapp(clinic, db, notifier):
    tools = ClinicTools(clinic, db, notifier, "77011234567", NOW)
    run(tools, "handoff_to_human", reason="Complaint")
    assert "Channel: WhatsApp\nContact: +77011234567" in notifier.sent[-1]
    assert "Reason: Complaint" in notifier.sent[-1]


def test_telegram_alert_has_username_link_and_phone(clinic, db, notifier):
    db.upsert_client("tg:555", "telegram", name="Aliya N", username="aliya_n", phone="+77011234567")
    tools = ClinicTools(clinic, db, notifier, "tg:555", NOW)
    run(tools, "book_appointment", **BOOKING)
    alert = notifier.sent[-1]
    assert "Channel: Telegram" in alert
    assert "Contact: @aliya_n (https://t.me/aliya_n), +77011234567, Aliya N" in alert


def test_telegram_without_username_gets_user_link(clinic, db, notifier):
    db.upsert_client("tg:555", "telegram")
    run(ClinicTools(clinic, db, notifier, "tg:555", NOW), "handoff_to_human", reason="Pain")
    assert "Contact: tg://user?id=555" in notifier.sent[-1]


def test_instagram_alert_and_cancellation(clinic, db, notifier):
    db.upsert_client("ig:987", "instagram")
    tools = ClinicTools(clinic, db, notifier, "ig:987", NOW)
    booked = run(tools, "book_appointment", **BOOKING, phone="+7 701 222 33 44")
    assert "Channel: Instagram\nContact: Instagram user id 987, +77012223344" in notifier.sent[-1]

    run(tools, "cancel_appointment", appointment_id=booked["appointment_id"])
    assert "CANCELLED" in notifier.sent[-1] and "Channel: Instagram" in notifier.sent[-1]


def test_fallback_handoff_mentions_channel(clinic, db, notifier):
    class BrokenLLM:
        def chat(self, messages, tools=None):
            raise RuntimeError("down")

    db.add_message("tg:555", "assistant", "earlier reply")
    ClinicAgent(BrokenLLM(), clinic, db, notifier, now_fn=lambda: NOW).reply("tg:555", "Hello")
    assert "needs a staff member" in notifier.sent[-1] and "Channel: Telegram" in notifier.sent[-1]
