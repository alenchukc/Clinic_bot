from .base import Contact, Deal


class NoCRM:
    def find_contact_by_phone(self, phone: str) -> str | None:
        return None

    def upsert_contact(self, contact: Contact) -> str | None:
        return None

    def create_deal(self, deal: Deal) -> str | None:
        return None

    def add_note(self, contact_id: str | None, text: str, deal_id: str | None = None) -> None:
        pass

    def set_deal_status(self, deal_id: str, status: str) -> None:
        pass

    def send_event(self, event: str, data: dict) -> None:
        pass
