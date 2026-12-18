import json
import re
from datetime import date, datetime, time, timedelta

from .channels import LABELS, TELEGRAM, WHATSAPP, channel_of
from .clinic import DAY_NAMES, WEEKDAYS, Clinic
from .db import Database, SlotTakenError
from .notifier import TelegramNotifier

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "find_free_slots",
            "description": "List free start times for a service on a given date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                    "service_id": {"type": "string", "description": "Service id from the services list"},
                },
                "required": ["date", "service_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "Book an appointment. Call only after the client confirmed service, date, time and name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "time": {"type": "string", "description": "HH:MM, one of the free slots"},
                    "patient_name": {"type": "string"},
                    "phone": {
                        "type": "string",
                        "description": (
                            "Client's phone number. Required in Telegram and Instagram unless already known. "
                            "In WhatsApp only if the client gave a different number than their WhatsApp."
                        ),
                    },
                },
                "required": ["service_id", "date", "time", "patient_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_appointments",
            "description": "List this client's upcoming appointments.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel one of this client's upcoming appointments by its id.",
            "parameters": {
                "type": "object",
                "properties": {"appointment_id": {"type": "integer"}},
                "required": ["appointment_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "handoff_to_human",
            "description": (
                "Ask a staff member to contact the client: complaints, medical questions, "
                "urgent pain, or anything you cannot answer from the clinic data."
            ),
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string", "description": "Short summary for the staff"}},
                "required": ["reason"],
            },
        },
    },
]


class ToolError(Exception):
    pass


def phone_from_chat_id(chat_id: str) -> str:
    digits = chat_id.split("@")[0]
    return f"+{digits}" if digits.isdigit() else digits


class ClinicTools:
    def __init__(self, clinic: Clinic, db: Database, notifier: TelegramNotifier, chat_id: str, now: datetime):
        self.clinic = clinic
        self.db = db
        self.notifier = notifier
        self.chat_id = chat_id
        self.channel = channel_of(chat_id)
        self.now = now
        self._handlers = {
            "find_free_slots": self.find_free_slots,
            "book_appointment": self.book_appointment,
            "list_my_appointments": self.list_my_appointments,
            "cancel_appointment": self.cancel_appointment,
            "handoff_to_human": self.handoff_to_human,
        }

    def run(self, name: str, raw_arguments: str) -> str:
        handler = self._handlers.get(name)
        if handler is None:
            return json.dumps({"ok": False, "error": f"Unknown tool: {name}"})
        try:
            args = json.loads(raw_arguments or "{}")
            if not isinstance(args, dict):
                raise ToolError("Arguments must be a JSON object.")
            result = handler(**args)
        except ToolError as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
        except (json.JSONDecodeError, TypeError) as e:
            return json.dumps({"ok": False, "error": f"Invalid arguments: {e}"})
        return json.dumps({"ok": True, **result}, ensure_ascii=False)

    def _parse_date(self, value: str) -> date:
        try:
            day = date.fromisoformat(str(value))
        except ValueError:
            raise ToolError("Date must be in YYYY-MM-DD format.")
        today = self.now.date()
        if day < today:
            raise ToolError("This date is in the past.")
        if day > today + timedelta(days=self.clinic.horizon_days):
            raise ToolError(f"Bookings are open only {self.clinic.horizon_days} days ahead.")
        return day

    def _service(self, service_id: str):
        service = self.clinic.service(str(service_id))
        if service is None:
            raise ToolError(f"Unknown service id. Valid ids: {', '.join(self.clinic.services)}")
        return service

    @staticmethod
    def _clean_name(value: str) -> str:
        name = " ".join(str(value).split())
        if not 2 <= len(name) <= 60 or not re.fullmatch(r"[\w .'-]+", name):
            raise ToolError("Please provide the patient's real name (2-60 letters).")
        return name

    def _client_info(self) -> str:
        client = self.db.get_client(self.chat_id)
        user_id = self.chat_id.split(":", 1)[-1]
        if self.channel == WHATSAPP:
            parts = [phone_from_chat_id(self.chat_id)]
        elif self.channel == TELEGRAM:
            username = client.username if client else ""
            parts = [f"@{username} (https://t.me/{username})" if username else f"tg://user?id={user_id}"]
        else:
            parts = [f"Instagram user id {user_id}"]
        if client and client.phone and client.phone not in parts:
            parts.append(client.phone)
        if client and client.name:
            parts.append(client.name)
        return f"Channel: {LABELS[self.channel]}\nContact: {', '.join(parts)}"

    def _clean_phone(self, value: str | None) -> str:
        if not value:
            if self.channel == WHATSAPP:
                return phone_from_chat_id(self.chat_id)
            client = self.db.get_client(self.chat_id)
            if client and client.phone:
                return client.phone
            raise ToolError("Phone number is required. Ask the client for their phone number first.")
        digits = re.sub(r"\D", "", str(value))
        if not 10 <= len(digits) <= 15:
            raise ToolError("Phone number looks invalid.")
        return f"+{digits}"

    def find_free_slots(self, date: str, service_id: str) -> dict:
        day = self._parse_date(date)
        service = self._service(service_id)
        weekday = DAY_NAMES[WEEKDAYS[day.weekday()]]
        if self.clinic.hours_for(day) is None:
            return {"date": day.isoformat(), "weekday": weekday, "closed": True, "slots": []}
        slots = self.clinic.free_slots(day, service, self.db.busy_intervals(day), self.now)
        return {
            "date": day.isoformat(),
            "weekday": weekday,
            "service": service.name,
            "slots": [s.strftime("%H:%M") for s in slots],
        }

    def book_appointment(
        self, service_id: str, date: str, time: str, patient_name: str, phone: str | None = None
    ) -> dict:
        day = self._parse_date(date)
        service = self._service(service_id)
        name = self._clean_name(patient_name)
        phone_number = self._clean_phone(phone)
        try:
            start_time = _parse_time(time)
        except ValueError:
            raise ToolError("Time must be in HH:MM format.")

        free = self.clinic.free_slots(day, service, self.db.busy_intervals(day), self.now)
        if start_time not in free:
            raise ToolError("This time is not available. Call find_free_slots and offer free times.")

        start = datetime.combine(day, start_time)
        end = start + timedelta(minutes=service.duration_min)
        try:
            appointment_id = self.db.create_appointment(self.chat_id, name, phone_number, service.id, start, end)
        except SlotTakenError as e:
            raise ToolError(str(e))
        if self.channel != WHATSAPP:
            self.db.upsert_client(self.chat_id, self.channel, phone=phone_number)

        self.notifier.send(
            f"New booking #{appointment_id}\n"
            f"Service: {service.name} ({service.price})\n"
            f"When: {start:%a %d %b %Y, %H:%M}-{end:%H:%M}\n"
            f"Patient: {name}\nPhone: {phone_number}\n{self._client_info()}"
        )
        return {
            "appointment_id": appointment_id,
            "service": service.name,
            "price": service.price,
            "start": start.strftime("%Y-%m-%d %H:%M"),
            "address": self.clinic.address,
        }

    def list_my_appointments(self) -> dict:
        items = self.db.appointments_for_chat(self.chat_id, after=self.now)
        return {
            "appointments": [
                {
                    "appointment_id": a.id,
                    "service": self.clinic.services[a.service_id].name if a.service_id in self.clinic.services else a.service_id,
                    "start": a.start_at.strftime("%Y-%m-%d %H:%M"),
                    "patient_name": a.patient_name,
                }
                for a in items
            ]
        }

    def cancel_appointment(self, appointment_id: int) -> dict:
        try:
            appointment = self.db.get_appointment(int(appointment_id))
        except (TypeError, ValueError):
            raise ToolError("appointment_id must be a number.")
        if appointment is None or appointment.chat_id != self.chat_id or appointment.status != "booked":
            raise ToolError("No upcoming appointment with this id in this chat.")
        if appointment.start_at <= self.now:
            raise ToolError("This appointment has already started or passed.")
        self.db.cancel_appointment(appointment.id)
        self.notifier.send(
            f"Booking #{appointment.id} CANCELLED by the client\n"
            f"When: {appointment.start_at:%a %d %b %Y, %H:%M}\nPatient: {appointment.patient_name}\n"
            f"Phone: {appointment.phone}\n{self._client_info()}"
        )
        return {"cancelled_appointment_id": appointment.id}

    def handoff_to_human(self, reason: str) -> dict:
        reason = " ".join(str(reason).split())[:500]
        self.notifier.send(
            f"Client needs a staff member\n{self._client_info()}\nReason: {reason}"
        )
        return {"handed_off": True}


def _parse_time(value: str) -> time:
    return datetime.strptime(str(value).strip(), "%H:%M").time()
