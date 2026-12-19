import httpx

from .. import safe_http
from .base import BOOKED, CANCELLED, Contact, CRMError, Deal

DEAL_TYPE_ID = 2
CONTACT_TYPE_ID = 3


class Bitrix24CRM:
    def __init__(
        self, webhook_url: str, stage_booked: str = "", stage_cancelled: str = "LOSE",
        http: httpx.Client | None = None, timeout: float = 10,
    ):
        if not webhook_url:
            raise ValueError("CRM_BITRIX24_WEBHOOK_URL is required for CRM_PROVIDER=bitrix24")
        self._url = webhook_url.rstrip("/")
        self._stages = {BOOKED: stage_booked, CANCELLED: stage_cancelled}
        self._http = http or httpx.Client(timeout=timeout)

    def _call(self, method: str, params: dict):
        try:
            response = self._http.post(f"{self._url}/{method}.json", json=params)
        except httpx.HTTPError as error:
            raise CRMError(f"{method}: request failed ({type(error).__name__})") from None
        try:
            data = response.json()
        except ValueError:
            safe_http.check(response, f"Bitrix24 {method}")
            raise CRMError(f"{method}: response is not JSON") from None
        if not isinstance(data, dict) or "error" in data or "error_description" in data:
            detail = data.get("error_description") or data.get("error") if isinstance(data, dict) else data
            raise CRMError(f"{method}: {detail}")
        safe_http.check(response, f"Bitrix24 {method}")
        return data.get("result")

    def find_contact_by_phone(self, phone: str) -> str | None:
        if not phone:
            return None
        result = self._call(
            "crm.duplicate.findbycomm", {"entity_type": "CONTACT", "type": "PHONE", "values": [phone]}
        )
        ids = result.get("CONTACT") if isinstance(result, dict) else None
        return str(ids[0]) if ids else None

    def upsert_contact(self, contact: Contact) -> str | None:
        if contact.crm_id:
            fields = {}
            if contact.name:
                fields["NAME"] = contact.name
            if contact.phone and self.find_contact_by_phone(contact.phone) != contact.crm_id:
                fields["PHONE"] = [{"VALUE": contact.phone, "VALUE_TYPE": "MOBILE"}]
            if fields:
                self._call("crm.contact.update", {"id": int(contact.crm_id), "fields": fields})
            return contact.crm_id

        fields = {"NAME": contact.name, "SOURCE_DESCRIPTION": f"ClinicBot, {contact.channel}"}
        if contact.phone:
            fields["PHONE"] = [{"VALUE": contact.phone, "VALUE_TYPE": "MOBILE"}]
        return str(self._call("crm.contact.add", {"fields": fields}))

    def create_deal(self, deal: Deal) -> str | None:
        fields = {"TITLE": deal.title, "COMMENTS": deal.comment}
        if deal.contact_id:
            fields["CONTACT_IDS"] = [int(deal.contact_id)]
        if self._stages[BOOKED]:
            fields["STAGE_ID"] = self._stages[BOOKED]
        return str(self._call("crm.deal.add", {"fields": fields}))

    def add_note(self, contact_id: str | None, text: str, deal_id: str | None = None) -> None:
        entity_id, type_id = (deal_id, DEAL_TYPE_ID) if deal_id else (contact_id, CONTACT_TYPE_ID)
        if not entity_id or not text.strip():
            return
        self._call(
            "crm.timeline.comment.add",
            {"fields": {"ENTITY_ID": int(entity_id), "ENTITY_TYPE_ID": type_id, "COMMENT": text}},
        )

    def set_deal_status(self, deal_id: str, status: str) -> None:
        stage = self._stages.get(status)
        if deal_id and stage:
            self._call("crm.deal.update", {"id": int(deal_id), "fields": {"STAGE_ID": stage}})

    def send_event(self, event: str, data: dict) -> None:
        pass
