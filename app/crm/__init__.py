import httpx

from .base import BOOKED, CANCELLED, Contact, CRMError, CRMProvider, Deal, SafeCRM
from .bitrix24 import Bitrix24CRM
from .none import NoCRM
from .webhook import WebhookCRM

PROVIDERS = ("none", "webhook", "bitrix24")


def build_crm(settings, http: httpx.Client | None = None) -> SafeCRM:
    name = settings.crm_provider.strip().lower() or "none"
    if name == "none":
        provider: CRMProvider = NoCRM()
    elif name == "webhook":
        provider = WebhookCRM(settings.crm_webhook_url, settings.crm_webhook_secret, http, settings.crm_timeout)
    elif name == "bitrix24":
        provider = Bitrix24CRM(
            settings.crm_bitrix24_webhook_url, settings.crm_bitrix24_stage_booked,
            settings.crm_bitrix24_stage_cancelled, http, settings.crm_timeout,
        )
    else:
        raise ValueError(f"Unknown CRM_PROVIDER={settings.crm_provider!r}. Use one of: {', '.join(PROVIDERS)}")
    return SafeCRM(provider)


__all__ = [
    "BOOKED", "CANCELLED", "Contact", "CRMError", "CRMProvider", "Deal", "SafeCRM",
    "Bitrix24CRM", "NoCRM", "WebhookCRM", "build_crm",
]
