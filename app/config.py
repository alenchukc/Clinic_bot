import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4o-mini"

    greenapi_url: str = "https://api.green-api.com"
    greenapi_instance_id: str = ""
    greenapi_token: str = ""
    greenapi_webhook_token: str = ""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    db_path: str = "clinicbot.db"
    clinic_file: str = "data/clinic.json"
    timezone: str = "Asia/Almaty"
    history_limit: int = 12


def get_settings() -> Settings:
    env = os.environ.get
    return Settings(
        llm_api_key=env("LLM_API_KEY", ""),
        llm_base_url=env("LLM_BASE_URL", ""),
        llm_model=env("LLM_MODEL", "gpt-4o-mini"),
        greenapi_url=env("GREENAPI_URL", "https://api.green-api.com").rstrip("/"),
        greenapi_instance_id=env("GREENAPI_INSTANCE_ID", ""),
        greenapi_token=env("GREENAPI_TOKEN", ""),
        greenapi_webhook_token=env("GREENAPI_WEBHOOK_TOKEN", ""),
        telegram_bot_token=env("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=env("TELEGRAM_CHAT_ID", ""),
        db_path=env("DB_PATH", "clinicbot.db"),
        clinic_file=env("CLINIC_FILE", "data/clinic.json"),
        timezone=env("CLINIC_TIMEZONE", "Asia/Almaty"),
        history_limit=int(env("HISTORY_LIMIT", "12")),
    )
