import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = 0.3
    eval_model: str = ""

    greenapi_url: str = "https://api.green-api.com"
    greenapi_instance_id: str = ""
    greenapi_token: str = ""
    greenapi_webhook_token: str = ""

    meta_access_token: str = ""
    meta_phone_number_id: str = ""
    meta_app_secret: str = ""
    meta_verify_token: str = ""
    meta_graph_version: str = "v23.0"

    instagram_access_token: str = ""
    instagram_account_id: str = ""
    instagram_app_secret: str = ""
    instagram_verify_token: str = ""
    instagram_graph_version: str = "v23.0"
    instagram_graph_host: str = "graph.facebook.com"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_client_bot_token: str = ""
    telegram_webhook_secret: str = ""

    crm_provider: str = "none"
    crm_timeout: float = 10
    crm_webhook_url: str = ""
    crm_webhook_secret: str = ""
    crm_bitrix24_webhook_url: str = ""
    crm_bitrix24_stage_booked: str = ""
    crm_bitrix24_stage_cancelled: str = "LOSE"

    allow_insecure_webhooks: bool = False
    rate_limit_messages: int = 10
    rate_limit_window_seconds: int = 60

    db_path: str = "clinicbot.db"
    clinic_file: str = "data/clinic.json"
    timezone: str = "Asia/Almaty"
    history_limit: int = 12

    @property
    def telegram_client_token(self) -> str:
        return self.telegram_client_bot_token or self.telegram_bot_token


def get_settings() -> Settings:
    env = os.environ.get
    return Settings(
        llm_api_key=env("LLM_API_KEY", ""),
        llm_base_url=env("LLM_BASE_URL", ""),
        llm_model=env("LLM_MODEL", "gpt-4o-mini"),
        llm_temperature=float(env("LLM_TEMPERATURE", "0.3")),
        eval_model=env("EVAL_MODEL", ""),
        greenapi_url=env("GREENAPI_URL", "https://api.green-api.com").rstrip("/"),
        greenapi_instance_id=env("GREENAPI_INSTANCE_ID", ""),
        greenapi_token=env("GREENAPI_TOKEN", ""),
        greenapi_webhook_token=env("GREENAPI_WEBHOOK_TOKEN", ""),
        meta_access_token=env("META_ACCESS_TOKEN", ""),
        meta_phone_number_id=env("META_PHONE_NUMBER_ID", ""),
        meta_app_secret=env("META_APP_SECRET", ""),
        meta_verify_token=env("META_VERIFY_TOKEN", ""),
        meta_graph_version=env("META_GRAPH_VERSION", "v23.0"),
        instagram_access_token=env("INSTAGRAM_ACCESS_TOKEN", ""),
        instagram_account_id=env("INSTAGRAM_ACCOUNT_ID", ""),
        instagram_app_secret=env("INSTAGRAM_APP_SECRET", ""),
        instagram_verify_token=env("INSTAGRAM_VERIFY_TOKEN", ""),
        instagram_graph_version=env("INSTAGRAM_GRAPH_VERSION", "v23.0"),
        instagram_graph_host=env("INSTAGRAM_GRAPH_HOST", "graph.facebook.com"),
        telegram_bot_token=env("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=env("TELEGRAM_CHAT_ID", ""),
        telegram_client_bot_token=env("TELEGRAM_CLIENT_BOT_TOKEN", ""),
        telegram_webhook_secret=env("TELEGRAM_WEBHOOK_SECRET", ""),
        crm_provider=env("CRM_PROVIDER", "none"),
        crm_timeout=float(env("CRM_TIMEOUT", "10")),
        crm_webhook_url=env("CRM_WEBHOOK_URL", ""),
        crm_webhook_secret=env("CRM_WEBHOOK_SECRET", ""),
        crm_bitrix24_webhook_url=env("CRM_BITRIX24_WEBHOOK_URL", ""),
        crm_bitrix24_stage_booked=env("CRM_BITRIX24_STAGE_BOOKED", ""),
        crm_bitrix24_stage_cancelled=env("CRM_BITRIX24_STAGE_CANCELLED", "LOSE"),
        allow_insecure_webhooks=env("ALLOW_INSECURE_WEBHOOKS", "").strip().lower() in ("1", "true", "yes"),
        rate_limit_messages=int(env("RATE_LIMIT_MESSAGES", "10")),
        rate_limit_window_seconds=int(env("RATE_LIMIT_WINDOW_SECONDS", "60")),
        db_path=env("DB_PATH", "clinicbot.db"),
        clinic_file=env("CLINIC_FILE", "data/clinic.json"),
        timezone=env("CLINIC_TIMEZONE", "Asia/Almaty"),
        history_limit=int(env("HISTORY_LIMIT", "12")),
    )
