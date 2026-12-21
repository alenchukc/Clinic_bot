"""Mask secrets (bot tokens, API keys) in every log line, exception texts included."""
import logging

MASK = "***"
MIN_SECRET_LENGTH = 8


class SecretFilter(logging.Filter):
    def __init__(self, secrets: list[str] | None = None):
        super().__init__()
        self.secrets: set[str] = set()
        self.add(secrets or [])

    def add(self, secrets: list[str]) -> None:
        self.secrets |= {s for s in secrets if s and len(s) >= MIN_SECRET_LENGTH}

    def mask(self, text: str) -> str:
        for secret in sorted(self.secrets, key=len, reverse=True):
            text = text.replace(secret, MASK)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        record.msg = self.mask(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = self.mask(logging.Formatter().formatException(record.exc_info))
        return True


_filter = SecretFilter()


def install(secrets: list[str]) -> SecretFilter:
    """Add the secrets to the filter on every root handler. Safe to call more than once."""
    _filter.add(secrets)
    for handler in logging.getLogger().handlers:
        if _filter not in handler.filters:
            handler.addFilter(_filter)
    return _filter
