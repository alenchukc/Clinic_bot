import json

import httpx
import pytest

from app.config import Settings
from app.crm import (
    BOOKED, CANCELLED, Bitrix24CRM, Contact, CRMError, Deal, NoCRM, SafeCRM, WebhookCRM, build_crm,
)
from app.crm.webhook import SIGNATURE_HEADER, sign

B24 = "https://clinic.bitrix24.com/rest/1/secretcode"


class Recorder:
    def __init__(self, responses: dict | None = None, status: int = 200):
        self.requests: list[httpx.Request] = []
        self.responses = responses or {}
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        method = request.url.path.rsplit("/", 1)[-1].removesuffix(".json")
        return httpx.Response(self.status, json=self.responses.get(method, {"result": True}))

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def calls(self) -> list[tuple[str, dict]]:
        return [
            (r.url.path.rsplit("/", 1)[-1].removesuffix(".json"), json.loads(r.content))
            for r in self.requests
        ]


def test_build_crm_selects_provider():
    assert isinstance(build_crm(Settings()).provider, NoCRM)
    webhook = build_crm(Settings(crm_provider="webhook", crm_webhook_url="https://hook.example/x"))
    assert isinstance(webhook.provider, WebhookCRM)
    bitrix = build_crm(Settings(crm_provider="Bitrix24", crm_bitrix24_webhook_url=B24))
    assert isinstance(bitrix.provider, Bitrix24CRM)
    with pytest.raises(ValueError):
        build_crm(Settings(crm_provider="amocrm"))
    with pytest.raises(ValueError):
        build_crm(Settings(crm_provider="webhook"))


def test_none_provider_does_nothing():
    crm = NoCRM()
    assert crm.find_contact_by_phone("+77011234567") is None
    assert crm.upsert_contact(Contact("tg:1", "telegram")) is None
    assert crm.create_deal(Deal(None, "x")) is None


def test_webhook_sends_signed_event():
    rec = Recorder()
    crm = WebhookCRM("https://hook.example/clinic", "s3cret", http=rec.client())
    crm.send_event("booking_created", {"appointment_id": 7, "patient": "Дана"})

    request = rec.requests[0]
    assert str(request.url) == "https://hook.example/clinic"
    assert request.headers["X-ClinicBot-Event"] == "booking_created"
    assert request.headers[SIGNATURE_HEADER] == sign(request.content, "s3cret")
    body = json.loads(request.content)
    assert body["event"] == "booking_created" and body["data"]["patient"] == "Дана" and body["sent_at"]


def test_webhook_without_secret_has_no_signature():
    rec = Recorder()
    WebhookCRM("https://hook.example/clinic", "", http=rec.client()).send_event("handoff", {})
    assert SIGNATURE_HEADER not in rec.requests[0].headers


def test_bitrix_finds_contact_with_findbycomm():
    rec = Recorder({"crm.duplicate.findbycomm": {"result": {"CONTACT": [275, 2297]}}})
    crm = Bitrix24CRM(B24, http=rec.client())
    assert crm.find_contact_by_phone("+77011234567") == "275"
    method, params = rec.calls()[0]
    assert method == "crm.duplicate.findbycomm"
    assert params == {"entity_type": "CONTACT", "type": "PHONE", "values": ["+77011234567"]}
    assert str(rec.requests[0].url) == f"{B24}/crm.duplicate.findbycomm.json"


def test_bitrix_not_found_returns_empty_array():
    rec = Recorder({"crm.duplicate.findbycomm": {"result": []}})
    assert Bitrix24CRM(B24, http=rec.client()).find_contact_by_phone("+77011234567") is None


def test_bitrix_creates_contact_and_deal():
    rec = Recorder({"crm.contact.add": {"result": 46}, "crm.deal.add": {"result": 394}})
    crm = Bitrix24CRM(B24, stage_booked="PREPARATION", http=rec.client())
    contact_id = crm.upsert_contact(Contact("tg:1", "telegram", "Aliya", "+77011234567"))
    deal_id = crm.create_deal(Deal(contact_id, "Cleaning 2026-12-17 10:00", "Booked via ClinicBot"))

    assert (contact_id, deal_id) == ("46", "394")
    (m1, contact), (m2, deal) = rec.calls()
    assert m1 == "crm.contact.add"
    assert contact["fields"]["NAME"] == "Aliya"
    assert contact["fields"]["PHONE"] == [{"VALUE": "+77011234567", "VALUE_TYPE": "MOBILE"}]
    assert m2 == "crm.deal.add"
    assert deal["fields"] == {
        "TITLE": "Cleaning 2026-12-17 10:00", "COMMENTS": "Booked via ClinicBot",
        "CONTACT_IDS": [46], "STAGE_ID": "PREPARATION",
    }


def test_bitrix_update_appends_only_new_phone():
    rec = Recorder({"crm.duplicate.findbycomm": {"result": {"CONTACT": [46]}}})
    crm = Bitrix24CRM(B24, http=rec.client())
    crm.upsert_contact(Contact("tg:1", "telegram", "Aliya N", "+77011234567", crm_id="46"))
    assert rec.calls()[-1] == ("crm.contact.update", {"id": 46, "fields": {"NAME": "Aliya N"}})

    rec.responses["crm.duplicate.findbycomm"] = {"result": []}
    crm.upsert_contact(Contact("tg:1", "telegram", "", "+77019998877", crm_id="46"))
    assert rec.calls()[-1] == ("crm.contact.update", {
        "id": 46, "fields": {"PHONE": [{"VALUE": "+77019998877", "VALUE_TYPE": "MOBILE"}]},
    })


def test_bitrix_note_and_stage():
    rec = Recorder()
    crm = Bitrix24CRM(B24, stage_cancelled="LOSE", http=rec.client())
    crm.add_note("46", "Prefers mornings")
    crm.add_note("46", "About this visit", deal_id="394")
    crm.set_deal_status("394", CANCELLED)
    crm.set_deal_status("394", BOOKED)
    assert rec.calls() == [
        ("crm.timeline.comment.add", {"fields": {"ENTITY_ID": 46, "ENTITY_TYPE_ID": 3, "COMMENT": "Prefers mornings"}}),
        ("crm.timeline.comment.add", {"fields": {"ENTITY_ID": 394, "ENTITY_TYPE_ID": 2, "COMMENT": "About this visit"}}),
        ("crm.deal.update", {"id": 394, "fields": {"STAGE_ID": "LOSE"}}),
    ]


def test_bitrix_error_response_raises():
    rec = Recorder({"crm.deal.add": {"error": "", "error_description": "Access denied"}}, status=400)
    with pytest.raises(CRMError, match="Access denied"):
        Bitrix24CRM(B24, http=rec.client()).create_deal(Deal("1", "x"))


def test_safe_crm_swallows_errors_and_timeouts():
    def timeout(request):
        raise httpx.ReadTimeout("timed out", request=request)

    http = httpx.Client(transport=httpx.MockTransport(timeout))
    safe = SafeCRM(Bitrix24CRM(B24, http=http))
    assert safe.find_contact_by_phone("+77011234567") is None
    assert safe.create_deal(Deal("1", "x")) is None
    safe.add_note("1", "text")

    broken = SafeCRM(WebhookCRM("https://hook.example/x", "s", http=Recorder(status=500).client()))
    broken.send_event("handoff", {"reason": "pain"})
