import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS appointments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id      TEXT NOT NULL,
    patient_name TEXT NOT NULL,
    phone        TEXT NOT NULL,
    service_id   TEXT NOT NULL,
    start_at     TEXT NOT NULL,
    end_at       TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'booked',
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_appointments_start ON appointments(start_at);

CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, id);

CREATE TABLE IF NOT EXISTS processed_webhooks (
    id_message TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clients (
    chat_id    TEXT PRIMARY KEY,
    channel    TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    username   TEXT NOT NULL DEFAULT '',
    phone      TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""

MIGRATIONS = [
    ("clients", "phone_verified", "INTEGER NOT NULL DEFAULT 0"),
    ("clients", "crm_contact_id", "TEXT NOT NULL DEFAULT ''"),
    ("appointments", "crm_deal_id", "TEXT NOT NULL DEFAULT ''"),
]

CLIENT_FIELDS = ("name", "username", "phone")

ISO = "%Y-%m-%dT%H:%M"


class SlotTakenError(Exception):
    pass


@dataclass
class Client:
    chat_id: str
    channel: str
    name: str
    username: str
    phone: str
    phone_verified: bool = False
    crm_contact_id: str = ""


@dataclass
class Appointment:
    id: int
    chat_id: str
    patient_name: str
    phone: str
    service_id: str
    start_at: datetime
    end_at: datetime
    status: str
    crm_deal_id: str = ""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        for table, column, ddl in MIGRATIONS:
            columns = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        self._conn.commit()

    def busy_intervals(self, day: date) -> list[tuple[datetime, datetime]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT start_at, end_at FROM appointments "
                "WHERE status = 'booked' AND start_at LIKE ?",
                (f"{day.isoformat()}%",),
            ).fetchall()
        return [(datetime.strptime(r["start_at"], ISO), datetime.strptime(r["end_at"], ISO)) for r in rows]

    def create_appointment(
        self, chat_id: str, patient_name: str, phone: str, service_id: str,
        start: datetime, end: datetime,
    ) -> int:
        with self._lock, self._conn:
            clash = self._conn.execute(
                "SELECT 1 FROM appointments WHERE status = 'booked' "
                "AND start_at < ? AND end_at > ? LIMIT 1",
                (end.strftime(ISO), start.strftime(ISO)),
            ).fetchone()
            if clash:
                raise SlotTakenError("This time has just been taken.")
            cur = self._conn.execute(
                "INSERT INTO appointments (chat_id, patient_name, phone, service_id, start_at, end_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chat_id, patient_name, phone, service_id, start.strftime(ISO), end.strftime(ISO), _utcnow()),
            )
            return int(cur.lastrowid)

    def appointments_for_chat(self, chat_id: str, after: datetime) -> list[Appointment]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM appointments WHERE chat_id = ? AND status = 'booked' AND start_at >= ? "
                "ORDER BY start_at",
                (chat_id, after.strftime(ISO)),
            ).fetchall()
        return [self._row_to_appointment(r) for r in rows]

    def get_appointment(self, appointment_id: int) -> Appointment | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
        return self._row_to_appointment(row) if row else None

    def cancel_appointment(self, appointment_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appointment_id,))

    @staticmethod
    def _row_to_appointment(row: sqlite3.Row) -> Appointment:
        return Appointment(
            id=row["id"], chat_id=row["chat_id"], patient_name=row["patient_name"], phone=row["phone"],
            service_id=row["service_id"], start_at=datetime.strptime(row["start_at"], ISO),
            end_at=datetime.strptime(row["end_at"], ISO), status=row["status"],
            crm_deal_id=row["crm_deal_id"],
        )

    def set_appointment_deal(self, appointment_id: int, deal_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE appointments SET crm_deal_id = ? WHERE id = ?", (deal_id, appointment_id))

    def add_message(self, chat_id: str, role: str, content: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO messages (chat_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (chat_id, role, content, _utcnow()),
            )

    def last_message_at(self, chat_id: str) -> datetime | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT created_at FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT 1", (chat_id,)
            ).fetchone()
        return datetime.fromisoformat(row["created_at"]) if row else None

    def history(self, chat_id: str, limit: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def get_client(self, chat_id: str) -> Client | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM clients WHERE chat_id = ?", (chat_id,)).fetchone()
        if row is None:
            return None
        return Client(
            row["chat_id"], row["channel"], row["name"], row["username"], row["phone"],
            bool(row["phone_verified"]), row["crm_contact_id"],
        )

    def upsert_client(
        self, chat_id: str, channel: str, phone_verified: bool | None = None, **fields: str | None
    ) -> None:
        values: dict = {k: v for k, v in fields.items() if k in CLIENT_FIELDS and v is not None}
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO clients (chat_id, channel, updated_at) VALUES (?, ?, ?)",
                (chat_id, channel, _utcnow()),
            )
            if "phone" in values:
                current = self._conn.execute(
                    "SELECT phone, phone_verified FROM clients WHERE chat_id = ?", (chat_id,)
                ).fetchone()
                same = current["phone"] == values["phone"]
                values["phone_verified"] = int(bool(phone_verified) or (same and bool(current["phone_verified"])))
            for key, value in values.items():
                self._conn.execute(
                    f"UPDATE clients SET {key} = ?, updated_at = ? WHERE chat_id = ?",
                    (value, _utcnow(), chat_id),
                )

    def set_client_crm_id(self, chat_id: str, crm_contact_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE clients SET crm_contact_id = ?, updated_at = ? WHERE chat_id = ?",
                (crm_contact_id, _utcnow(), chat_id),
            )

    def mark_processed(self, id_message: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO processed_webhooks (id_message, created_at) VALUES (?, ?)",
                (id_message, _utcnow()),
            )
            return cur.rowcount == 1
