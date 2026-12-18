import json
from dataclasses import dataclass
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
        self.greeting: str = data.get("greeting") or (
            f"Hello! This is {self.name}. I can tell you about our services and prices, "
            f"book an appointment or cancel one. Just write what you need."
        )
        self.services: dict[str, Service] = {
            s["id"]: Service(**s) for s in data["services"]
        }
        self.hours: dict[str, tuple[time, time] | None] = {}
        for day in WEEKDAYS:
            value = data["working_hours"].get(day)
            self.hours[day] = (
                (time.fromisoformat(value[0]), time.fromisoformat(value[1])) if value else None
            )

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
