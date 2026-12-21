import json
import re
from datetime import date, datetime, time, timedelta
from html import escape

from .channels import LABELS, TELEGRAM, WHATSAPP, channel_of, phone_from_chat_id
from .clinic import DAY_NAMES, WEEKDAYS, Clinic
from .crm.service import CRMService
from .db import Database, SlotTakenError
from .notifier import TelegramNotifier


def link(url: str, text: str) -> str:
    return f'<a href="{escape(url)}">{escape(text)}</a>'


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "find_free_slots",
            "description": (
                "Free start times for a service on a given date. Offer the client the 3-4 times in 'suggested'; "
                "use the full 'slots' list only to check a time the client asked for."
            ),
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
            "description": (
                "Book an appointment. Call only after the client clearly confirmed service, date, time and name. "
                "On success the system sends the confirmation to the client itself."
            ),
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
                "Ask a staff member to contact the client: complaints, discounts, medical questions, "
                "urgent pain, a request for a person, or anything you cannot answer from the clinic data. "
                "The system then sends the client a standard message itself."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Short summary for the staff"},
                    "urgent": {
                        "type": "boolean",
                        "description": "true for acute pain, swelling, bleeding or another urgent problem",
                    },
                },
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_client_note",
            "description": (
                "Save a comment or wish of the current client to the clinic CRM, "
                "for example a preferred doctor or time of day."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "The note, up to 1000 characters"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_client_info",
            "description": "Update the current client's name or phone number when the client asks for it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "phone": {"type": "string"},
                },
            },
        },
    },
]

MAX_NOTE = 1000


class ToolError(Exception):
    pass


class ClinicTools:
    def __init__(
        self, clinic: Clinic, db: Database, notifier: TelegramNotifier, chat_id: str, now: datetime,
        crm: CRMService | None = None, client_message: str | None = None,
    ):
        self.client_message = client_message
        self.clinic = clinic
        self.db = db
        self.notifier = notifier
        self.crm = crm or CRMService(None, db)
        self.chat_id = chat_id
        self.channel = channel_of(chat_id)
        self.now = now
        self._handlers = {
            "find_free_slots": self.find_free_slots,
            "book_appointment": self.book_appointment,
            "list_my_appointments": self.list_my_appointments,
            "cancel_appointment": self.cancel_appointment,
            "handoff_to_human": self.handoff_to_human,
            "save_client_note": self.save_client_note,
            "update_client_info": self.update_client_info,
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
        """Channel and contact lines for an alert, as Telegram HTML with a link to the client."""
        client = self.db.get_client(self.chat_id)
        user_id = self.chat_id.split(":", 1)[-1]
        username = client.username if client else ""
        phone = ""
        if self.channel == WHATSAPP:
            phone = phone_from_chat_id(self.chat_id)
            digits = phone.lstrip("+")
            parts = [link(f"https://wa.me/{digits}", phone) if digits.isdigit() else escape(phone)]
        elif self.channel == TELEGRAM:
            parts = [
                link(f"https://t.me/{username}", f"@{username}") if username
                else link(f"tg://user?id={user_id}", f"Telegram user {user_id}")
            ]
        else:
            parts = [
                link(f"https://instagram.com/{username}", f"@{username}") if username
                else escape(f"Instagram user id {user_id}")
            ]
        if client and client.phone and client.phone != phone:
            parts.append(escape(client.phone))
        if client and client.name:
            parts.append(escape(client.name))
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
        slots = [s.strftime("%H:%M") for s in self.clinic.free_slots(day, service, self.db.busy_intervals(day), self.now)]
        return {
            "date": day.isoformat(),
            "weekday": weekday,
            "service": service.name,
            "suggested": suggest(slots),
            "slots": slots,
        }

    def book_appointment(
        self, service_id: str, date: str, time: str, patient_name: str, phone: str | None = None
    ) -> dict:
        if self.client_message is not None and not is_confirmation(self.client_message):
            raise ToolError(
                "The client has not confirmed yet. Repeat service, date, time and name in one line and ask "
                "\"Confirm?\". Call book_appointment only after the client answers yes."
            )
        day = self._parse_date(date)
        service = self._service(service_id)
        name = self._clean_name(patient_name)
        phone_number = self._clean_phone(phone)
        try:
            start_time = _parse_time(time)
        except ValueError:
            raise ToolError("Time must be in HH:MM format.")

        limit = self.clinic.max_upcoming_bookings
        if len(self.db.appointments_for_chat(self.chat_id, after=self.now)) >= limit:
            raise ToolError(
                f"This client already has {limit} upcoming appointments, the most allowed. "
                "Offer to reschedule or cancel one of them, or call handoff_to_human."
            )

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
            f"Service: {escape(service.name)} ({escape(service.price)})\n"
            f"When: {start:%a %d %b %Y, %H:%M}-{end:%H:%M}\n"
            f"Patient: {escape(name)}\nPhone: {escape(phone_number)}\n{self._client_info()}"
        )
        self.crm.booking_created(self.db.get_appointment(appointment_id), service.name, service.price)
        return {
            "appointment_id": appointment_id,
            "service_id": service.id,
            "service": service.name,
            "price": service.price,
            "start": start.strftime("%Y-%m-%d %H:%M"),
            "address": self.clinic.address,
        }

    def list_my_appointments(self, **_ignored) -> dict:
        """Takes no arguments; models sometimes pass a date or a name, which changes nothing."""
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
            f"When: {appointment.start_at:%a %d %b %Y, %H:%M}\nPatient: {escape(appointment.patient_name)}\n"
            f"Phone: {escape(appointment.phone)}\n{self._client_info()}"
        )
        self.crm.booking_cancelled(appointment)
        return {
            "cancelled_appointment_id": appointment.id,
            "service_id": appointment.service_id,
            "start": appointment.start_at.strftime("%Y-%m-%d %H:%M"),
        }

    def handoff_to_human(self, reason: str, urgent: bool = False) -> dict:
        reason = " ".join(str(reason).split())[:500]
        urgent = urgent is True or str(urgent).lower() == "true" or is_urgent(reason)
        title = "URGENT: client reports pain, swelling or bleeding" if urgent else "Client needs a staff member"
        self.notifier.send(f"{title}\n{self._client_info()}\nReason: {escape(reason)}")
        self.crm.handoff(self.chat_id, reason)
        return {"handed_off": True, "urgent": urgent}

    def save_client_note(self, text: str) -> dict:
        if not isinstance(text, str):
            raise ToolError("text must be a string.")
        note = " ".join(text.split())
        if not note:
            raise ToolError("The note is empty.")
        if len(note) > MAX_NOTE:
            raise ToolError(f"The note is too long, keep it under {MAX_NOTE} characters.")
        self.crm.add_note(self.chat_id, note)
        return {"saved": True}

    def update_client_info(self, name: str | None = None, phone: str | None = None) -> dict:
        if not name and not phone:
            raise ToolError("Give a new name or a new phone number.")
        clean_name = self._clean_name(name) if name else None
        clean_phone = self._clean_phone(phone) if phone else None
        self.db.upsert_client(self.chat_id, self.channel, name=clean_name, phone=clean_phone)
        self.crm.contact_updated(self.chat_id)
        updated = {"name": clean_name, "phone": clean_phone}
        return {"updated": {k: v for k, v in updated.items() if v}}


URGENT_WORDS = re.compile(
    r"pain|swell|bleed|emergenc|бол(?:ит|ят|ь\b|и\b|ью)|опух|от[её]к|кров|ауыр|ісік|ісін|қан кет",
    re.IGNORECASE,
)


def is_urgent(reason: str) -> bool:
    """A handoff reason that speaks of pain, swelling or bleeding, even if the model forgot urgent=true."""
    return bool(URGENT_WORDS.search(reason))


CONFIRMATION = re.compile(
    r"\b(да|ага|угу|ок|окей|хорошо|конечно|верно|подтверждаю|подтвердить|подтверждаем|давайте|согласен|согласна|"
    r"yes|yeah|yep|yup|sure|ok|okay|confirm|confirmed|correct|right|go ahead|"
    r"иә|ия|жарайды|дұрыс|растаймын|келісемін)\b|👍|✅",
    re.IGNORECASE,
)


def is_confirmation(text: str) -> bool:
    """The client's message says yes: booking is allowed only then."""
    return bool(CONFIRMATION.search(text))


SUGGESTED_SLOTS = 4


def suggest(slots: list[str], count: int = SUGGESTED_SLOTS) -> list[str]:
    """A few free times spread over the day, so the client gets a short choice and not the whole list."""
    if len(slots) <= count:
        return list(slots)
    step = (len(slots) - 1) / (count - 1)
    return [slots[round(i * step)] for i in range(count)]


def _parse_time(value: str) -> time:
    return datetime.strptime(str(value).strip(), "%H:%M").time()
