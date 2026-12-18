from ..channels import WHATSAPP, channel_of, phone_from_chat_id
from ..db import Appointment, Database
from .base import CANCELLED, Contact, Deal, SafeCRM
from .none import NoCRM


class CRMService:
    def __init__(self, crm: SafeCRM | None, db: Database):
        self.crm = crm or SafeCRM(NoCRM())
        self.db = db

    def _contact(self, chat_id: str) -> tuple[Contact, bool]:
        channel = channel_of(chat_id)
        client = self.db.get_client(chat_id)
        if channel == WHATSAPP:
            phone, verified = phone_from_chat_id(chat_id), True
        else:
            phone = client.phone if client else ""
            verified = bool(client and client.phone_verified)
        contact = Contact(
            chat_id=chat_id,
            channel=channel,
            name=client.name if client else "",
            phone=phone,
            crm_id=(client.crm_contact_id or None) if client else None,
        )
        return contact, verified

    def _sync_contact(self, chat_id: str, name: str = "") -> Contact:
        contact, verified = self._contact(chat_id)
        if name:
            contact.name = name
        if not contact.crm_id and verified and contact.phone:
            contact.crm_id = self.crm.find_contact_by_phone(contact.phone)
        crm_id = self.crm.upsert_contact(contact)
        if crm_id:
            contact.crm_id = crm_id
            client = self.db.get_client(chat_id)
            if client is None or client.crm_contact_id != crm_id:
                self.db.upsert_client(chat_id, contact.channel)
                self.db.set_client_crm_id(chat_id, crm_id)
        return contact

    def _client_data(self, contact: Contact) -> dict:
        client = self.db.get_client(contact.chat_id)
        return {
            "chat_id": contact.chat_id,
            "channel": contact.channel,
            "name": contact.name,
            "phone": contact.phone,
            "username": client.username if client else "",
            "crm_contact_id": contact.crm_id,
        }

    def booking_created(self, appointment: Appointment, service_name: str, price: str) -> None:
        contact = self._sync_contact(appointment.chat_id, name=appointment.patient_name)
        title = f"{service_name}, {appointment.start_at:%Y-%m-%d %H:%M}"
        comment = (
            f"Booked via ClinicBot ({contact.channel}).\n"
            f"Patient: {appointment.patient_name}\nPhone: {appointment.phone}\nPrice: {price}"
        )
        deal_id = self.crm.create_deal(Deal(contact.crm_id, title, comment))
        if deal_id:
            self.db.set_appointment_deal(appointment.id, deal_id)
        self.crm.send_event("booking_created", {
            "client": self._client_data(contact),
            "appointment": {
                "id": appointment.id,
                "service": service_name,
                "price": price,
                "start": appointment.start_at.strftime("%Y-%m-%d %H:%M"),
                "end": appointment.end_at.strftime("%Y-%m-%d %H:%M"),
                "patient_name": appointment.patient_name,
                "phone": appointment.phone,
                "crm_deal_id": deal_id,
            },
        })

    def booking_cancelled(self, appointment: Appointment) -> None:
        contact, _ = self._contact(appointment.chat_id)
        if appointment.crm_deal_id:
            self.crm.set_deal_status(appointment.crm_deal_id, CANCELLED)
        self.crm.send_event("booking_cancelled", {
            "client": self._client_data(contact),
            "appointment": {
                "id": appointment.id,
                "start": appointment.start_at.strftime("%Y-%m-%d %H:%M"),
                "patient_name": appointment.patient_name,
                "crm_deal_id": appointment.crm_deal_id or None,
            },
        })

    def handoff(self, chat_id: str, reason: str) -> None:
        contact, _ = self._contact(chat_id)
        if contact.crm_id or contact.phone:
            contact = self._sync_contact(chat_id)
        if contact.crm_id:
            self.crm.add_note(contact.crm_id, f"Client asked for a staff member: {reason}")
        self.crm.send_event("handoff", {"client": self._client_data(contact), "reason": reason})

    def add_note(self, chat_id: str, text: str) -> None:
        contact = self._sync_contact(chat_id)
        if contact.crm_id:
            self.crm.add_note(contact.crm_id, f"Client note: {text}")
        self.crm.send_event("note_added", {"client": self._client_data(contact), "note": text})

    def contact_updated(self, chat_id: str) -> None:
        contact = self._sync_contact(chat_id)
        self.crm.send_event("contact_updated", {"client": self._client_data(contact)})

