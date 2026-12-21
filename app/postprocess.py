"""Clean every model reply before it is sent, and stop replies with prices the clinic never set."""
import re

from .clinic import AMOUNT, Clinic, amount_value

# A sum with a currency: "70 000 ₸", "70000 тг", "25 000 тенге", "$60", "60 USD", "KZT 7000".
CURRENCY_AFTER = r"(?:₸|тг\b|тенге|теңге|kzt\b|usd\b|\$|долл\w*)"
CURRENCY_BEFORE = r"(?:\$|usd\b|kzt\b)"
PRICE = re.compile(
    rf"{CURRENCY_BEFORE}\s?(?P<before>{AMOUNT})|(?P<after>{AMOUNT})\s?{CURRENCY_AFTER}",
    re.IGNORECASE,
)

UNKNOWN_PRICE = "unknown_price"
EMPTY = "empty"


def strip_markdown(text: str) -> str:
    text = text.replace("**", "").replace("__", "").replace("`", "")
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s*#+\s*", "", line)
        line = re.sub(r"^\s*[-*]\s+", "• ", line)
        lines.append(line.rstrip())
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def prices_in(text: str) -> list[int]:
    return [amount_value(m.group("before") or m.group("after")) for m in PRICE.finditer(text)]


def postprocess_reply(text: str | None, clinic: Clinic, lang: str) -> tuple[str, list[str]]:
    """The reply to send and a list of warnings.

    Removes markdown and extra blank lines. A price that is not in the clinic data turns the reply into
    the "unknown" template (warning "unknown_price: ..."); an empty reply turns into "error" ("empty").
    """
    cleaned = strip_markdown(text or "")
    if not cleaned:
        return clinic.render_template("error", lang), [EMPTY]
    allowed = clinic.allowed_amounts()
    invented = [p for p in prices_in(cleaned) if p not in allowed]
    if invented:
        return clinic.render_template("unknown", lang), [f"{UNKNOWN_PRICE}: {', '.join(map(str, invented))}"]
    return cleaned, []
