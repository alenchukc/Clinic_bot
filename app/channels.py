WHATSAPP = "whatsapp"
TELEGRAM = "telegram"
INSTAGRAM = "instagram"

PREFIXES = {"tg:": TELEGRAM, "ig:": INSTAGRAM}
LABELS = {WHATSAPP: "WhatsApp", TELEGRAM: "Telegram", INSTAGRAM: "Instagram"}


def phone_from_chat_id(chat_id: str) -> str:
    digits = chat_id.split("@")[0]
    return f"+{digits}" if digits.isdigit() else digits


def channel_of(chat_id: str) -> str:
    for prefix, channel in PREFIXES.items():
        if chat_id.startswith(prefix):
            return channel
    return WHATSAPP
