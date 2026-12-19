import hashlib
import hmac
import json
from datetime import datetime, timezone

import httpx

from .. import safe_http
from .none import NoCRM

SIGNATURE_HEADER = "X-ClinicBot-Signature"


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class WebhookCRM(NoCRM):
    def __init__(self, url: str, secret: str, http: httpx.Client | None = None, timeout: float = 10):
        if not url:
            raise ValueError("CRM_WEBHOOK_URL is required for CRM_PROVIDER=webhook")
        self._url = url
        self._secret = secret
        self._http = http or httpx.Client(timeout=timeout)

    def send_event(self, event: str, data: dict) -> None:
        body = json.dumps(
            {"event": event, "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "data": data},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json", "X-ClinicBot-Event": event}
        if self._secret:
            headers[SIGNATURE_HEADER] = sign(body, self._secret)
        safe_http.request("CRM webhook", self._http.post, self._url, content=body, headers=headers)
