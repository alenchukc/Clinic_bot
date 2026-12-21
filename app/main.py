import json
import logging
from datetime import datetime
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from .agent import ClinicAgent
from .clinic import DEFAULT_FOREIGN_CONTACT, Clinic
from .config import Settings, get_settings
from .crm import build_crm
from .crm.service import CRMService
from .db import Database
from . import instagram, meta, redact, telegram_channel
from .channels import INSTAGRAM, TELEGRAM
from .llm import OpenAICompatibleLLM
from .notifier import TelegramNotifier
from .ratelimit import RateLimiter
from .whatsapp import GreenApiClient, IncomingMessage, is_authorized, parse_incoming

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _name in ("httpx", "httpcore", "openai"):
    logging.getLogger(_name).setLevel(logging.WARNING)
log = logging.getLogger("clinicbot")


FOREIGN_CONTACT_ANSWER = DEFAULT_FOREIGN_CONTACT


class Sender(Protocol):
    def send_message(self, chat_id: str, text: str) -> None: ...


class TelegramSender(Protocol):
    def send_message(self, chat_id: str, text: str, reply_markup: dict | None = None) -> None: ...


def build_agent(settings: Settings, db: Database) -> ClinicAgent:
    if not settings.llm_api_key:
        raise RuntimeError("LLM_API_KEY is not set. Copy .env.example to .env and fill it in.")
    tz = ZoneInfo(settings.timezone)
    return ClinicAgent(
        llm=OpenAICompatibleLLM(
            settings.llm_api_key, settings.llm_model, settings.llm_base_url, settings.llm_temperature
        ),
        clinic=Clinic.from_file(settings.clinic_file),
        db=db,
        notifier=TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id),
        now_fn=lambda: datetime.now(tz).replace(tzinfo=None, second=0, microsecond=0),
        history_limit=settings.history_limit,
        crm=CRMService(build_crm(settings), db),
    )


def create_app(
    settings: Settings | None = None, db: Database | None = None,
    agent: ClinicAgent | None = None, greenapi_sender: Sender | None = None,
    meta_sender: Sender | None = None, telegram_sender: TelegramSender | None = None,
    instagram_sender: Sender | None = None,
    clinic: Clinic | None = None,
    instagram_profile: Callable[[str], dict[str, str]] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    redact.install([
        settings.llm_api_key, settings.greenapi_token, settings.greenapi_webhook_token, settings.meta_access_token,
        settings.meta_app_secret, settings.instagram_access_token, settings.instagram_app_secret,
        settings.telegram_bot_token, settings.telegram_client_bot_token, settings.telegram_webhook_secret,
        settings.crm_webhook_secret, settings.crm_bitrix24_webhook_url,
    ])
    db = db or Database(settings.db_path)
    agent = agent or build_agent(settings, db)
    greenapi_sender = greenapi_sender or GreenApiClient(
        settings.greenapi_url, settings.greenapi_instance_id, settings.greenapi_token
    )
    meta_sender = meta_sender or meta.MetaClient(
        settings.meta_access_token, settings.meta_phone_number_id, settings.meta_graph_version
    )

    telegram_sender = telegram_sender or telegram_channel.TelegramChannelClient(settings.telegram_client_token)
    if instagram_sender is None:
        instagram_sender = instagram.InstagramClient(
            settings.instagram_access_token,
            settings.instagram_account_id,
            settings.instagram_graph_version,
            settings.instagram_graph_host,
        )
        instagram_profile = instagram_profile or instagram_sender.get_profile
    clinic = clinic or Clinic.from_file(settings.clinic_file)

    app = FastAPI(title="ClinicBot", version="1.1")

    if settings.allow_insecure_webhooks:
        log.warning("ALLOW_INSECURE_WEBHOOKS is on: webhooks without a secret accept any request. Local use only.")

    limiter = RateLimiter(settings.rate_limit_messages, settings.rate_limit_window_seconds)

    def within_limit(chat_id: str) -> bool:
        """Drop messages from a chat that writes faster than the limit, so it cannot run up LLM costs."""
        if limiter.allow(chat_id):
            return True
        log.warning("Rate limit hit for %s, message dropped", chat_id)
        return False

    def require_secret(secret: str, name: str) -> None:
        """Reject the webhook unless its secret is set, so a forgotten setting never opens it to anyone."""
        if not secret and not settings.allow_insecure_webhooks:
            log.warning("Webhook request rejected: %s is not set", name)
            raise HTTPException(status_code=503, detail=f"{name} is not set")

    def handle(message: IncomingMessage, sender: Sender) -> None:
        answer = agent.reply(message.chat_id, message.text)
        try:
            sender.send_message(message.chat_id, answer)
        except Exception:
            log.exception("Could not send WhatsApp reply to %s", message.chat_id)

    def handle_instagram(message: IncomingMessage) -> None:
        db.upsert_client(message.chat_id, INSTAGRAM)
        client = db.get_client(message.chat_id)
        if instagram_profile and not (client and client.username):
            profile = instagram_profile(message.chat_id)
            if profile:
                db.upsert_client(message.chat_id, INSTAGRAM, **profile)
        handle(message, instagram_sender)

    def handle_telegram(message: telegram_channel.TelegramMessage) -> None:
        chat_id = message.chat_id
        db.upsert_client(chat_id, TELEGRAM, name=message.name, username=message.username)

        if message.kind == telegram_channel.START:
            answer = clinic.greeting
            db.add_message(chat_id, "assistant", answer)
        elif message.kind == telegram_channel.FOREIGN_CONTACT:
            answer = clinic.text("foreign_contact")
        elif message.kind == telegram_channel.CONTACT:
            db.upsert_client(chat_id, TELEGRAM, phone=message.phone, phone_verified=True)
            answer = agent.reply(chat_id, f"Client shared phone {message.phone}")
        else:
            answer = agent.reply(chat_id, message.text)

        client = db.get_client(chat_id)
        has_phone = bool(client and client.phone)
        markup = (
            telegram_channel.REMOVE_KEYBOARD if has_phone
            else telegram_channel.share_phone_keyboard(clinic.text("share_phone_button"))
        )
        try:
            telegram_sender.send_message(chat_id, answer, reply_markup=markup)
        except Exception:
            log.exception("Could not send Telegram reply to %s", chat_id)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/webhook/greenapi")
    async def greenapi_webhook(
        request: Request, background: BackgroundTasks, authorization: str | None = Header(default=None),
    ) -> dict:
        require_secret(settings.greenapi_webhook_token, "GREENAPI_WEBHOOK_TOKEN")
        if not is_authorized(authorization, settings.greenapi_webhook_token):
            raise HTTPException(status_code=401, detail="Invalid webhook token")
        try:
            payload = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be JSON")

        message = parse_incoming(payload) if isinstance(payload, dict) else None
        if message and db.mark_processed(message.id_message) and within_limit(message.chat_id):
            background.add_task(handle, message, greenapi_sender)
        return {"ok": True}

    @app.get("/webhook/meta", response_class=PlainTextResponse)
    def meta_verify(
        mode: str = Query(default="", alias="hub.mode"),
        token: str = Query(default="", alias="hub.verify_token"),
        challenge: str = Query(default="", alias="hub.challenge"),
    ) -> str:
        result = meta.verify_webhook(mode, token, challenge, settings.meta_verify_token)
        if result is None:
            raise HTTPException(status_code=403, detail="Verification failed")
        return result

    @app.post("/webhook/meta")
    async def meta_webhook(
        request: Request, background: BackgroundTasks,
        signature: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    ) -> dict:
        require_secret(settings.meta_app_secret, "META_APP_SECRET")
        body = await request.body()
        if not meta.verify_signature(body, signature, settings.meta_app_secret):
            raise HTTPException(status_code=401, detail="Invalid signature")
        try:
            payload = json.loads(body)
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be JSON")

        messages = meta.parse_incoming(payload) if isinstance(payload, dict) else []
        for message in messages:
            if db.mark_processed(message.id_message) and within_limit(message.chat_id):
                background.add_task(handle, message, meta_sender)
        return {"ok": True}

    @app.get("/webhook/instagram", response_class=PlainTextResponse)
    def instagram_verify(
        mode: str = Query(default="", alias="hub.mode"),
        token: str = Query(default="", alias="hub.verify_token"),
        challenge: str = Query(default="", alias="hub.challenge"),
    ) -> str:
        result = meta.verify_webhook(mode, token, challenge, settings.instagram_verify_token)
        if result is None:
            raise HTTPException(status_code=403, detail="Verification failed")
        return result

    @app.post("/webhook/instagram")
    async def instagram_webhook(
        request: Request, background: BackgroundTasks,
        signature: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    ) -> dict:
        require_secret(settings.instagram_app_secret, "INSTAGRAM_APP_SECRET")
        body = await request.body()
        if not meta.verify_signature(body, signature, settings.instagram_app_secret):
            raise HTTPException(status_code=401, detail="Invalid signature")
        try:
            payload = json.loads(body)
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be JSON")

        messages = instagram.parse_incoming(payload) if isinstance(payload, dict) else []
        for message in messages:
            if db.mark_processed(f"{instagram.PREFIX}{message.id_message}") and within_limit(message.chat_id):
                background.add_task(handle_instagram, message)
        return {"ok": True}

    @app.post("/webhook/telegram")
    async def telegram_webhook(
        request: Request, background: BackgroundTasks,
        secret: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
    ) -> dict:
        require_secret(settings.telegram_webhook_secret, "TELEGRAM_WEBHOOK_SECRET")
        if not telegram_channel.is_authorized(secret, settings.telegram_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid secret token")
        try:
            payload = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be JSON")

        message = telegram_channel.parse_update(payload) if isinstance(payload, dict) else None
        if (
            message and db.mark_processed(f"{telegram_channel.PREFIX}{message.update_id}")
            and within_limit(message.chat_id)
        ):
            background.add_task(handle_telegram, message)
        return {"ok": True}

    return app
