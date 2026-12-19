import logging
import re

import httpx

from . import safe_http
from .whatsapp import IncomingMessage

log = logging.getLogger(__name__)

PREFIX = "ig:"
USERNAME = re.compile(r"[A-Za-z0-9._]{1,30}")
MAX_BYTES = 1000


def parse_incoming(payload: dict) -> list[IncomingMessage]:
    if payload.get("object") != "instagram":
        return []
    messages = []
    for entry in payload.get("entry") or []:
        account_id = str(entry.get("id", ""))
        for event in entry.get("messaging") or []:
            message = event.get("message")
            if not isinstance(message, dict) or message.get("is_echo"):
                continue
            sender = str((event.get("sender") or {}).get("id", ""))
            text = message.get("text")
            if not sender or sender == account_id or not message.get("mid"):
                continue
            if not isinstance(text, str) or not text.strip():
                continue
            messages.append(IncomingMessage(
                id_message=message["mid"],
                chat_id=f"{PREFIX}{sender}",
                sender_name="",
                text=text,
            ))
    return messages


def _fitting_chars(text: str, limit: int) -> int:
    return len(text.encode("utf-8")[:limit].decode("utf-8", errors="ignore"))


def split_text(text: str, limit: int = MAX_BYTES) -> list[str]:
    chunks = []
    text = text.strip()
    while text:
        if len(text.encode("utf-8")) <= limit:
            chunks.append(text)
            break
        cut = _fitting_chars(text, limit)
        space = max(text.rfind("\n", 0, cut + 1), text.rfind(" ", 0, cut + 1))
        if space > cut // 2:
            cut = space
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return chunks


DEFAULT_GRAPH_HOST = "graph.facebook.com"


def normalize_host(host: str) -> str:
    host = host.strip().removeprefix("https://").removeprefix("http://").strip("/")
    return host or DEFAULT_GRAPH_HOST


class InstagramClient:
    def __init__(
        self,
        access_token: str,
        account_id: str,
        graph_version: str = "v23.0",
        graph_host: str = DEFAULT_GRAPH_HOST,
    ):
        host = normalize_host(graph_host)
        self._base = f"https://{host}/{graph_version}"
        self._url = f"{self._base}/{account_id}/messages"
        self._headers = {"Authorization": f"Bearer {access_token}"}

    def send_message(self, chat_id: str, text: str) -> None:
        recipient = {"id": chat_id.removeprefix(PREFIX)}
        for chunk in split_text(text):
            safe_http.post(
                "Instagram",
                self._url,
                headers=self._headers,
                json={"recipient": recipient, "message": {"text": chunk}},
                timeout=30,
            )

    def get_profile(self, user_id: str) -> dict[str, str]:
        """The client's Instagram username and name, or an empty dict if Instagram does not give them."""
        try:
            response = safe_http.request(
                "Instagram profile",
                httpx.get,
                f"{self._base}/{user_id.removeprefix(PREFIX)}",
                headers=self._headers,
                params={"fields": "username,name"},
                timeout=15,
            )
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("profile is not an object")
        except (safe_http.APIError, ValueError) as error:
            log.warning("Could not get Instagram profile of %s: %s", user_id, error)
            return {}
        profile = {}
        username = str(data.get("username") or "")
        if USERNAME.fullmatch(username):
            profile["username"] = username
        name = " ".join(str(data.get("name") or "").split())[:60]
        if name:
            profile["name"] = name
        return profile
