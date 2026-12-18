import json

from app.crm import BOOKED, CANCELLED, SafeCRM
from app.crm.service import CRMService
from app.db import Database
from app.tools import TOOL_SPECS, ClinicTools

from .conftest import NOW

WA = "77011234567@c.us"
TG = "tg:555"
OTHER_TG = "tg:777"
BOOKING = dict(service_id="consultation", date="2026-12-17", time="12:00")


class FakeCRM:
    def __init__(self, existing: dict[str, str] | None = None):
        self.existing = existing or {}
        self.calls: list[tuple] = []
        self.events: list[tuple[str, dict]] = []
        self._next = 100

    def find_contact_by_phone(self, phone):
        self.calls.append(("find", phone))
        return self.existing.get(phone)

    def upsert_contact(self, contact):
        self.calls.append(("upsert", contact.chat_id, contact.crm_id, contact.name, contact.phone))
        if contact.crm_id:
            return contact.crm_id
        self._next += 1
        return f"c{self._next}"

    def create_deal(self, deal):
        self.calls.append(("deal", deal.contact_id, deal.title))
        self._next += 1
        return f"d{self._next}"

    def add_note(self, contact_id, text, deal_id=None):
        self.calls.append(("note", contact_id, text))

    def set_deal_status(self, deal_id, status):
        self.calls.append(("status", deal_id, status))

    def send_event(self, event, data):
        self.events.append((event, data))


def make(clinic, db, notifier, chat, crm):
    return ClinicTools(clinic, db, notifier, chat, NOW, CRMService(SafeCRM(crm), db))


def run(tools, tool, **args):
    return json.loads(tools.run(tool, json.dumps(args)))


def test_booking_creates_contact_and_deal_in_code(clinic, db, notifier):
    crm = FakeCRM()
    booked = run(make(clinic, db, notifier, WA, crm), "book_appointment", **BOOKING, patient_name="Aliya")
    assert booked["ok"]

    assert ("find", "+77011234567") in crm.calls
    deal = next(c for c in crm.calls if c[0] == "deal")
    contact_id = db.get_client(WA).crm_contact_id
    assert deal[1] == contact_id and "2026-12-17 12:00" in deal[2]
    assert db.get_appointment(booked["appointment_id"]).crm_deal_id.startswith("d")
    event, data = crm.events[-1]
    assert event == "booking_created" and data["client"]["chat_id"] == WA


def test_existing_crm_contact_found_by_verified_phone(clinic, db, notifier):
    crm = FakeCRM(existing={"+77011234567": "c42"})
    run(make(clinic, db, notifier, WA, crm), "book_appointment", **BOOKING, patient_name="Aliya")
    assert db.get_client(WA).crm_contact_id == "c42"
    assert ("upsert", WA, "c42", "Aliya", "+77011234567") in crm.calls


def test_typed_phone_is_not_used_to_find_existing_contact(clinic, db, notifier):
    crm = FakeCRM(existing={"+77011234567": "c42"})
    tools = make(clinic, db, notifier, TG, crm)
    run(tools, "book_appointment", **BOOKING, patient_name="Mallory", phone="+77011234567")
    assert not [c for c in crm.calls if c[0] == "find"]
    assert db.get_client(TG).crm_contact_id not in ("", "c42")


def test_shared_telegram_contact_is_verified(clinic, db, notifier):
    db.upsert_client(TG, "telegram", phone="+77011234567", phone_verified=True)
    crm = FakeCRM(existing={"+77011234567": "c42"})
    run(make(clinic, db, notifier, TG, crm), "book_appointment", **BOOKING, patient_name="Aliya")
    assert db.get_client(TG).crm_contact_id == "c42"

    db.upsert_client(TG, "telegram", phone="+77019990000")
    assert not db.get_client(TG).phone_verified


def test_cancellation_moves_deal_to_cancelled(clinic, db, notifier):
    crm = FakeCRM()
    tools = make(clinic, db, notifier, WA, crm)
    booked = run(tools, "book_appointment", **BOOKING, patient_name="Aliya")
    deal_id = db.get_appointment(booked["appointment_id"]).crm_deal_id

    assert run(tools, "cancel_appointment", appointment_id=booked["appointment_id"])["ok"]
    assert ("status", deal_id, CANCELLED) in crm.calls
    assert crm.events[-1][0] == "booking_cancelled"
    assert BOOKED != CANCELLED


def test_handoff_adds_note_and_event(clinic, db, notifier):
    crm = FakeCRM()
    run(make(clinic, db, notifier, WA, crm), "handoff_to_human", reason="Tooth pain")
    contact_id = db.get_client(WA).crm_contact_id
    assert ("note", contact_id, "Client asked for a staff member: Tooth pain") in crm.calls
    assert crm.events[-1][0] == "handoff" and crm.events[-1][1]["reason"] == "Tooth pain"


def test_save_client_note_goes_to_current_client_only(clinic, db, notifier):
    db.upsert_client(TG, "telegram", phone="+77011111111")
    db.set_client_crm_id(TG, "c1")
    db.upsert_client(OTHER_TG, "telegram", phone="+77012222222")
    db.set_client_crm_id(OTHER_TG, "c2")
    crm = FakeCRM()

    other = make(clinic, db, notifier, OTHER_TG, crm)
    assert run(other, "save_client_note", text="  Prefers   mornings ")["ok"]
    notes = [c for c in crm.calls if c[0] == "note"]
    assert notes == [("note", "c2", "Client note: Prefers mornings")]

    hijack = run(other, "save_client_note", text="x", contact_id="c1")
    assert not hijack["ok"]
    assert [c for c in crm.calls if c[0] == "note"] == notes


def test_save_client_note_validation(clinic, db, notifier):
    tools = make(clinic, db, notifier, WA, FakeCRM())
    assert not run(tools, "save_client_note", text="   ")["ok"]
    assert not run(tools, "save_client_note", text="a" * 1001)["ok"]
    assert not run(tools, "save_client_note", text=["list"])["ok"]


def test_update_client_info_changes_only_current_client(clinic, db, notifier):
    db.upsert_client(OTHER_TG, "telegram", name="Bob", phone="+77012222222")
    crm = FakeCRM()
    tools = make(clinic, db, notifier, TG, crm)

    result = run(tools, "update_client_info", name="Aliya N", phone="+7 701 333 44 55")
    assert result["ok"] and result["updated"] == {"name": "Aliya N", "phone": "+77013334455"}
    assert db.get_client(TG).name == "Aliya N" and db.get_client(TG).phone == "+77013334455"
    assert db.get_client(OTHER_TG).name == "Bob" and db.get_client(OTHER_TG).phone == "+77012222222"
    assert crm.events[-1][0] == "contact_updated" and crm.events[-1][1]["client"]["chat_id"] == TG

    assert not run(tools, "update_client_info")["ok"]
    assert not run(tools, "update_client_info", name="x")["ok"]
    assert not run(tools, "update_client_info", phone="123")["ok"]
    assert not run(tools, "update_client_info", name="Eve", chat_id=OTHER_TG)["ok"]


def test_tools_never_take_crm_or_chat_ids():
    for spec in TOOL_SPECS:
        props = spec["function"]["parameters"].get("properties", {})
        assert not {"contact_id", "deal_id", "chat_id", "crm_id"} & set(props)


def test_crm_failure_does_not_break_booking(clinic, db, notifier):
    class BrokenCRM(FakeCRM):
        def upsert_contact(self, contact):
            raise TimeoutError("CRM is down")

        def send_event(self, event, data):
            raise ConnectionError("no network")

    booked = run(make(clinic, db, notifier, WA, BrokenCRM()), "book_appointment", **BOOKING, patient_name="Aliya")
    assert booked["ok"]
    assert "New booking" in notifier.sent[-1]


def test_old_database_is_migrated(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, patient_name TEXT NOT NULL,
            phone TEXT NOT NULL, service_id TEXT NOT NULL, start_at TEXT NOT NULL, end_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'booked', created_at TEXT NOT NULL
        );
        INSERT INTO appointments (chat_id, patient_name, phone, service_id, start_at, end_at, created_at)
        VALUES ('7701@c.us', 'Old', '+7701', 'xray', '2026-12-18T09:00', '2026-12-18T09:30', 'x');
    """)
    conn.close()

    db = Database(path)
    old = db.get_appointment(1)
    assert old.patient_name == "Old" and old.crm_deal_id == ""
