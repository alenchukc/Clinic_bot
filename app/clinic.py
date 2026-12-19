import json
from dataclasses import dataclass, fields
from datetime import date, datetime, time, timedelta
from pathlib import Path

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES = {
    "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
    "fri": "Friday", "sat": "Saturday", "sun": "Sunday",
}

Interval = tuple[datetime, datetime]


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    price: str
    duration_min: int
    description: str = ""


DEFAULT_FALLBACK = (
    "Sorry, I couldn't process that right now. A clinic administrator will message you shortly."
)
DEFAULT_FOREIGN_CONTACT = "Please share your own contact with the button below, or type your phone number."


@dataclass(frozen=True)
class Assistant:
    name: str = ""
    greeting: str = (
        "Hello! This is {clinic_name}. I'm {assistant_name}, the online administrator. "
        "I can tell you about prices, book an appointment or change one. How can I help?"
    )
    greeting_without_name: str = (
        "Hello! This is {clinic_name}. I can tell you about our services and prices, "
        "book an appointment or cancel one. Just write what you need."
    )
    welcome_back: str = "Welcome back! How can I help?"
    default_language: str = "en"
    tone: str = "Polite, warm and simple, no bureaucratic language."
    emoji: bool = True
    signature: str = ""
    fallback: str = DEFAULT_FALLBACK
    foreign_contact: str = DEFAULT_FOREIGN_CONTACT
    share_phone_button: str = "Share phone number"

    @classmethod
    def from_dict(cls, data: dict | None) -> "Assistant":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in (data or {}).items() if k in known and v is not None}
        if "emoji" in values:
            values["emoji"] = bool(values["emoji"])
        return cls(**{k: v if k == "emoji" else str(v) for k, v in values.items()})


def render(template: str, **values: str) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


def overlaps(a: Interval, b: Interval) -> bool:
    return a[0] < b[1] and b[0] < a[1]


class Clinic:
    def __init__(self, data: dict):
        self.name: str = data["name"]
        self.address: str = data.get("address", "")
        self.phone: str = data.get("phone", "")
        self.step = timedelta(minutes=int(data.get("slot_step_minutes", 30)))
        self.horizon_days: int = int(data.get("booking_horizon_days", 30))
        self.faq: list[dict] = data.get("faq", [])
        self.assistant = Assistant.from_dict(data.get("assistant"))
        self.services: dict[str, Service] = {
            s["id"]: Service(**s) for s in data["services"]
        }
        self.hours: dict[str, tuple[time, time] | None] = {}
        for day in WEEKDAYS:
            value = data["working_hours"].get(day)
            self.hours[day] = (
                (time.fromisoformat(value[0]), time.fromisoformat(value[1])) if value else None
            )

    def _render(self, template: str) -> str:
        return render(template, clinic_name=self.name, assistant_name=self.assistant.name)

    @property
    def greeting(self) -> str:
        a = self.assistant
        return self._render(a.greeting if a.name else a.greeting_without_name)

    @property
    def welcome_back(self) -> str:
        return self._render(self.assistant.welcome_back)

    @classmethod
    def from_file(cls, path: str | Path) -> "Clinic":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def service(self, service_id: str) -> Service | None:
        return self.services.get(service_id)

    def hours_for(self, day: date) -> tuple[time, time] | None:
        return self.hours[WEEKDAYS[day.weekday()]]

    def free_slots(
        self, day: date, service: Service, busy: list[Interval], now: datetime
    ) -> list[time]:
        hours = self.hours_for(day)
        if hours is None:
            return []
        start = datetime.combine(day, hours[0])
        close = datetime.combine(day, hours[1])
        duration = timedelta(minutes=service.duration_min)

        slots = []
        current = start
        while current + duration <= close:
            candidate = (current, current + duration)
            if current > now and not any(overlaps(candidate, b) for b in busy):
                slots.append(current.time())
            current += self.step
        return slots

    def describe(self) -> str:
        lines = [f"Clinic: {self.name}", f"Address: {self.address}", f"Phone: {self.phone}", "", "Working hours:"]
        for day in WEEKDAYS:
            hours = self.hours[day]
            value = f"{hours[0]:%H:%M}-{hours[1]:%H:%M}" if hours else "closed"
            lines.append(f"- {DAY_NAMES[day]}: {value}")
        lines += ["", "Services (id | name | price | duration):"]
        for s in self.services.values():
            lines.append(f"- {s.id} | {s.name} | {s.price} | {s.duration_min} min. {s.description}")
        if self.faq:
            lines += ["", "FAQ:"]
            lines += [f"- {item['q']}: {item['a']}" for item in self.faq]
        return "\n".join(lines)
