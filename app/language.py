import re

KAZAKH_LETTERS = set("әғқңөұүһіӘҒҚҢӨҰҮҺІ")
KAZAKH_WORDS = {
    "салем", "сәлем", "салам", "сәлеметсіз", "салеметсиз", "салеметсіз", "рахмет", "иә", "жоқ",
    "қалай", "қанша", "тұрады", "керек", "ассалаумағалейкум",
}
WORD = re.compile(r"[^\W\d_]+")
# Replies that say nothing about the language of the conversation: "да" in an English chat stays English.
NEUTRAL_WORDS = {"да", "нет", "ок", "окей", "ага", "угу", "иә", "ия", "жоқ", "yes", "no", "ok", "okay", "yep"}


def is_cyrillic(char: str) -> bool:
    return "\u0400" <= char <= "\u04ff"


def detect_language(text: str) -> str | None:
    """Guess "kk", "ru" or "en" from the script of the text; None if it has no letters."""
    words = WORD.findall(text.lower())
    letters = [c for word in words for c in word]
    if not letters:
        return None
    cyrillic = sum(is_cyrillic(c) for c in letters)
    if cyrillic * 2 < len(letters):
        return "en"
    if any(c in KAZAKH_LETTERS for c in letters) or any(w in KAZAKH_WORDS for w in words):
        return "kk"
    return "ru"


def conversation_language(text: str, earlier_client_messages: list[str], default: str) -> str:
    """The language to answer in: the latest client message that has letters decides.

    Messages without letters ("5", "10:30", emoji) and bare yes/no/ok do not decide: then the client's
    previous messages count, newest first, and finally the clinic default.
    """
    for message in [text, *reversed(earlier_client_messages)]:
        words = WORD.findall(message.lower())
        if words and all(word in NEUTRAL_WORDS for word in words):
            continue
        language = detect_language(message)
        if language:
            return language
    return default
