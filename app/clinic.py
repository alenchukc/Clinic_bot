import json
from dataclasses import dataclass, field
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
DEFAULT_GREETING = (
    "Hi! This is the virtual assistant of {clinic_name} 🦷\n"
    "I can share prices, check free times and book your visit — e.g. \"How much is a cleaning?\" "
    "or \"Book me for tomorrow\". How can I help?"
)
DEFAULT_TONE = "Warm, calm and to the point, like a caring clinic receptionist."

Texts = dict[str, str]

DEFAULT_TEXTS: dict[str, Texts] = {
    "greeting": {"en": DEFAULT_GREETING},
    "welcome_back": {"en": "Welcome back! How can I help?"},
    "fallback": {"en": DEFAULT_FALLBACK},
    "signature": {},
    "foreign_contact": {"en": DEFAULT_FOREIGN_CONTACT},
    "share_phone_button": {"en": "Share phone number"},
}


def _texts(value, language: str) -> Texts:
    """A text given as {"ru": ..., "en": ...} or as one string in the default language."""
    if isinstance(value, dict):
        return {str(k).lower(): str(v) for k, v in value.items() if v}
    return {language: str(value)} if value else {}


@dataclass(frozen=True)
class Assistant:
    default_language: str = "en"
    tone: str = DEFAULT_TONE
    emoji: bool = True
    texts: dict[str, Texts] = field(default_factory=lambda: {k: dict(v) for k, v in DEFAULT_TEXTS.items()})

    @classmethod
    def from_dict(cls, data: dict | None) -> "Assistant":
        data = data or {}
        language = str(data.get("default_language") or "en").lower()
        texts = {key: _texts(data.get(key), language) or dict(default) for key, default in DEFAULT_TEXTS.items()}
        return cls(
            default_language=language,
            tone=str(data.get("tone") or DEFAULT_TONE),
            emoji=bool(data.get("emoji", True)),
            texts=texts,
        )

    def text(self, key: str, language: str | None = None) -> str:
        """The text in the given language, else in the default language, else in English, else any."""
        variants = self.texts.get(key, {})
        for lang in (language, self.default_language, "en"):
            if lang and variants.get(lang.lower()):
                return variants[lang.lower()]
        return next(iter(variants.values()), "")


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
        self.max_upcoming_bookings: int = int(data.get("max_upcoming_bookings", 3))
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

    def text(self, key: str, language: str | None = None) -> str:
        return render(self.assistant.text(key, language), clinic_name=self.name)

    @property
    def greeting(self) -> str:
        return self.greeting_for(None)

    @property
    def welcome_back(self) -> str:
        return self.welcome_back_for(None)

    def greeting_for(self, language: str | None) -> str:
        return self.text("greeting", language)

    def welcome_back_for(self, language: str | None) -> str:
        return self.text("welcome_back", language)

    def fallback_for(self, language: str | None) -> str:
        return self.text("fallback", language)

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
