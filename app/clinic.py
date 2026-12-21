import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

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
    names: dict[str, str] = field(default_factory=dict, hash=False, compare=False)

    def name_in(self, language: str | None) -> str:
        """The service name in the given language, else the name from the clinic file."""
        return self.names.get((language or "").lower()) or self.name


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
    "ask_help": {"en": "How can I help?"},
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


# Messages the code sends itself instead of the model. A clinic file overrides them in "templates".
DEFAULT_TEMPLATES: dict[str, Texts] = {
    "booking_confirmed": {"en": (
        "You're booked ✅\nService: {service}\nDate and time: {date}, {time}\nAddress: {address}\n"
        "If your plans change, just message us here and we'll reschedule or cancel."
    )},
    "booking_cancelled": {"en": (
        "Your appointment is cancelled: {service}, {date}, {time}. "
        "If you'd like to book again, just message us here."
    )},
    "handoff": {"en": "Your question has been passed to our administrator — they'll reply here during working hours."},
    "urgent": {"en": (
        "For severe pain, swelling or bleeding, please call us: {phone}. If it's an emergency, call 103. "
        "Your message has already been passed to our administrator."
    )},
    "unknown": {"en": "Let me check this with our administrator — they'll reply here."},
    "error": {"en": "Sorry, I can't reply right now. Our administrator will message you here shortly."},
}

PLACEHOLDER = re.compile(r"\{(\w+)\}")
DEFAULT_PHONE = "+7 700 000 00 00"
EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
EN_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# A money amount: "70 000", "70000", "70.000" or "1 200 000". Spaces may be non-breaking.
AMOUNT = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?!\d)|\d+"


def amount_value(raw: str) -> int:
    return int(re.sub(r"\D", "", raw))


def amounts_in(text: str) -> set[int]:
    """Every number in a price string such as "от 25 000 ₸" or "$60-$80"."""
    return {amount_value(m) for m in re.findall(AMOUNT, text)}


def render(template: str, **values: str) -> str:
    """Fill {placeholders}. An unknown one is logged and left as it is, so a typo never breaks a reply."""
    def fill(match: re.Match) -> str:
        key = match.group(1)
        if key in values:
            return str(values[key])
        log.warning("Unknown placeholder {%s} in a template", key)
        return match.group(0)

    return PLACEHOLDER.sub(fill, template)


def format_date(day: date, language: str | None) -> str:
    """17.12.2026 in Russian and Kazakh, "Thu, 17 Dec" in English."""
    if language == "en":
        return f"{EN_WEEKDAYS[day.weekday()]}, {day.day} {EN_MONTHS[day.month - 1]}"
    return day.strftime("%d.%m.%Y")


def overlaps(a: Interval, b: Interval) -> bool:
    return a[0] < b[1] and b[0] < a[1]


class Clinic:
    def __init__(self, data: dict):
        self.name: str = data["name"]
        self.address: str = data.get("address", "")
        self.phone: str = data.get("phone") or DEFAULT_PHONE
        self.step = timedelta(minutes=int(data.get("slot_step_minutes", 30)))
        self.horizon_days: int = int(data.get("booking_horizon_days", 30))
        self.max_upcoming_bookings: int = int(data.get("max_upcoming_bookings", 3))
        self.faq: list[dict] = data.get("faq", [])
        self.assistant = Assistant.from_dict(data.get("assistant"))
        self.services: dict[str, Service] = {
            s["id"]: Service(**s) for s in data["services"]
        }
        language = self.assistant.default_language
        self.templates: dict[str, Texts] = {
            key: {**default, **_texts((data.get("templates") or {}).get(key), language)}
            for key, default in DEFAULT_TEMPLATES.items()
        }
        for key, value in (data.get("templates") or {}).items():
            self.templates.setdefault(key, _texts(value, language))
        self.hours: dict[str, tuple[time, time] | None] = {}
        for day in WEEKDAYS:
            value = data["working_hours"].get(day)
            self.hours[day] = (
                (time.fromisoformat(value[0]), time.fromisoformat(value[1])) if value else None
            )

    def text(self, key: str, language: str | None = None) -> str:
        return render(self.assistant.text(key, language), clinic_name=self.name)

    def render_template(self, key: str, lang: str | None, **values: str) -> str:
        """A message from the "templates" section in the client's language.

        Falls back to the clinic's default language, then English. {clinic_name}, {address} and {phone}
        come from the clinic data; other placeholders from values.
        """
        variants = self.templates.get(key)
        if not variants:
            raise KeyError(f"Unknown template: {key}")
        text = next(
            (variants[l] for l in (lang, self.assistant.default_language, "en") if l and l in variants),
            next(iter(variants.values())),
        )
        return render(text, clinic_name=self.name, address=self.address, phone=self.phone, **values)

    def allowed_amounts(self) -> set[int]:
        """Every money amount that appears in the clinic data: service prices and FAQ answers."""
        amounts: set[int] = set()
        for s in self.services.values():
            amounts |= amounts_in(s.price)
        for item in self.faq:
            amounts |= amounts_in(str(item.get("a", "")))
        return amounts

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
        return self.render_template("error", language)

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
            names = "; ".join(f"{lang}: {name}" for lang, name in s.names.items())
            name = f"{s.name} ({names})" if names else s.name
            lines.append(f"- {s.id} | {name} | {s.price} | {s.duration_min} min. {s.description}")
        if self.faq:
            lines += ["", "FAQ:"]
            lines += [f"- {item['q']}: {item['a']}" for item in self.faq]
        return "\n".join(lines)
