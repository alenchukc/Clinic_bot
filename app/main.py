import hmac
import json
import logging
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from .agent import ClinicAgent
from .clinic import Clinic
from .config import Settings, get_settings
from .db import Database
from . import meta
from .llm import OpenAICompatibleLLM
from .notifier import TelegramNotifier
from .whatsapp import GreenApiClient, IncomingMessage, is_authorized, parse_incoming

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("clinicbot")


class Sender(Protocol):
    def send_message(self, chat_id: str, text: str) -> None: ...


def build_agent(settings: Settings, db: Database) -> ClinicAgent:
    if not settings.llm_api_key:
        raise RuntimeError("LLM_API_KEY is not set. Copy .env.example to .env and fill it in.")
    tz = ZoneInfo(settings.timezone)
    return ClinicAgent(
        llm=OpenAICompatibleLLM(settings.llm_api_key, settings.llm_model, settings.llm_base_url),
        clinic=Clinic.from_file(settings.clinic_file),
        db=db,
        notifier=TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id),
        now_fn=lambda: datetime.now(tz).replace(tzinfo=None, second=0, microsecond=0),
        history_limit=settings.history_limit,
    )


def create_app(
    settings: Settings | None = None, db: Database | None = None,
    agent: ClinicAgent | None = None, greenapi_sender: Sender | None = None,
    meta_sender: Sender | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    db = db or Database(settings.db_path)
    agent = agent or build_agent(settings, db)
    greenapi_sender = greenapi_sender or GreenApiClient(
        settings.greenapi_url, settings.greenapi_instance_id, settings.greenapi_token
    )
    meta_sender = meta_sender or meta.MetaClient(
        settings.meta_access_token, settings.meta_phone_number_id, settings.meta_graph_version
    )

    app = FastAPI(title="ClinicBot", version="1.1")

    def handle(message: IncomingMessage, sender: Sender) -> None:
        answer = agent.reply(message.chat_id, message.text)
        try:
            sender.send_message(message.chat_id, answer)
        except Exception:
            log.exception("Could not send WhatsApp reply to %s", message.chat_id)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/webhook/greenapi")
    async def greenapi_webhook(
        request: Request, background: BackgroundTasks, authorization: str | None = Header(default=None),
    ) -> dict:
        if not is_authorized(authorization, settings.greenapi_webhook_token):
            raise HTTPException(status_code=401, detail="Invalid webhook token")
        try:
            payload = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be JSON")

        message = parse_incoming(payload) if isinstance(payload, dict) else None
        if message and db.mark_processed(message.id_message):
            background.add_task(handle, message, greenapi_sender)
        return {"ok": True}

    @app.get("/webhook/meta", response_class=PlainTextResponse)
    def meta_verify(
        mode: str = Query(default="", alias="hub.mode"),
        token: str = Query(default="", alias="hub.verify_token"),
        challenge: str = Query(default="", alias="hub.challenge"),
    ) -> str:
        expected = settings.meta_verify_token
        if mode != "subscribe" or not expected or not hmac.compare_digest(token.encode(), expected.encode()):
            raise HTTPException(status_code=403, detail="Verification failed")
        return challenge

    @app.post("/webhook/meta")
    async def meta_webhook(
        request: Request, background: BackgroundTasks,
        signature: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    ) -> dict:
        body = await request.body()
        if not meta.verify_signature(body, signature, settings.meta_app_secret):
            raise HTTPException(status_code=401, detail="Invalid signature")
        try:
            payload = json.loads(body)
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be JSON")

        messages = meta.parse_incoming(payload) if isinstance(payload, dict) else []
        for message in messages:
            if db.mark_processed(message.id_message):
                background.add_task(handle, message, meta_sender)
        return {"ok": True}

    return app
