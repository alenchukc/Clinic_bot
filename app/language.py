import re

KAZAKH_LETTERS = set("әғқңөұүһіӘҒҚҢӨҰҮҺІ")
KAZAKH_WORDS = {
    "салем", "сәлем", "салам", "сәлеметсіз", "салеметсиз", "салеметсіз", "рахмет", "иә", "жоқ",
    "қалай", "қанша", "тұрады", "керек", "ассалаумағалейкум",
}
WORD = re.compile(r"[^\W\d_]+")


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
