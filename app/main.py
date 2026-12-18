import logging
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from .agent import ClinicAgent
from .clinic import Clinic
from .config import Settings, get_settings
from .db import Database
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
    agent: ClinicAgent | None = None, sender: Sender | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    db = db or Database(settings.db_path)
    agent = agent or build_agent(settings, db)
    sender = sender or GreenApiClient(settings.greenapi_url, settings.greenapi_instance_id, settings.greenapi_token)

    app = FastAPI(title="ClinicBot", version="1.0")

    def handle(message: IncomingMessage) -> None:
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
            background.add_task(handle, message)
        return {"ok": True}

    return app
