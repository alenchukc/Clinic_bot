import logging

from app.config import get_settings
from app.db import Database
from app.main import build_agent

CHAT_ID = "77000000000@c.us"


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    settings = get_settings()
    if not settings.llm_api_key:
        raise SystemExit("Set LLM_API_KEY in .env first (see .env.example).")
    agent = build_agent(settings, Database(settings.db_path))
    print("ClinicBot demo. Type your message, or 'exit' to quit.\n")
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in {"exit", "quit"}:
            break
        if text:
            print(f"Bot: {agent.reply(CHAT_ID, text)}\n")


if __name__ == "__main__":
    main()
