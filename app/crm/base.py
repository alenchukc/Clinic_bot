import logging
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger(__name__)

BOOKED = "booked"
CANCELLED = "cancelled"


class CRMError(Exception):
    pass


@dataclass
class Contact:
    chat_id: str
    channel: str
    name: str = ""
    phone: str = ""
    crm_id: str | None = None


@dataclass
class Deal:
    contact_id: str | None
    title: str
    comment: str = ""


class CRMProvider(Protocol):
    def find_contact_by_phone(self, phone: str) -> str | None: ...

    def upsert_contact(self, contact: Contact) -> str | None: ...

    def create_deal(self, deal: Deal) -> str | None: ...

    def add_note(self, contact_id: str | None, text: str, deal_id: str | None = None) -> None: ...

    def set_deal_status(self, deal_id: str, status: str) -> None: ...

    def send_event(self, event: str, data: dict) -> None: ...


class SafeCRM:
    def __init__(self, provider: CRMProvider):
        self.provider = provider

    def _call(self, method: str, *args, **kwargs):
        try:
            return getattr(self.provider, method)(*args, **kwargs)
        except Exception:
            log.exception("CRM call %s failed", method)
            return None

    def find_contact_by_phone(self, phone: str) -> str | None:
        return self._call("find_contact_by_phone", phone)

    def upsert_contact(self, contact: Contact) -> str | None:
        return self._call("upsert_contact", contact)

    def create_deal(self, deal: Deal) -> str | None:
        return self._call("create_deal", deal)

    def add_note(self, contact_id: str | None, text: str, deal_id: str | None = None) -> None:
        self._call("add_note", contact_id, text, deal_id)

    def set_deal_status(self, deal_id: str, status: str) -> None:
        self._call("set_deal_status", deal_id, status)

    def send_event(self, event: str, data: dict) -> None:
        self._call("send_event", event, data)
