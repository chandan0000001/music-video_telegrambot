"""
Logging Configuration
Custom logger with token redaction to prevent accidental credential leakage in logs.
"""
import os
import re
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Iterable, Optional

from config import LOGS_DIR, BOT_TOKEN, GMAIL_APP_PASSWORD, TELEGRAM_API_HASH

# Regex matching standard Telegram Bot Tokens: e.g. 123456789:ABCdefGHIjklMNOpqrsTUVwxyz1234567
TOKEN_REGEX = re.compile(r"(?:(?<=bot)|(?<![A-Za-z0-9_]))\d{8,12}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")
_PLACEHOLDER_SECRETS = frozenset({
    "PASTE_NEW_REGENERATED_BOT_TOKEN_HERE",
    "YOUR_BOT_TOKEN_HERE",
    "YOUR_16_CHAR_GMAIL_APP_PASSWORD",
})


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Mask Telegram bot tokens and configured runtime secrets in log text."""
    if not text:
        return text
    masked = TOKEN_REGEX.sub("[REDACTED_BOT_TOKEN]", text)
    masked = re.sub(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", r"\1[REDACTED_PROXY]@", masked)
    for secret in extra_secrets:
        if secret and len(secret) >= 8 and secret not in _PLACEHOLDER_SECRETS and secret in masked:
            masked = masked.replace(secret, "[REDACTED_SECRET]")
    return masked


class RedactingFilter(logging.Filter):
    """Filter that masks Telegram bot tokens and configured secrets in all logged records."""

    def __init__(self, token_to_mask: Optional[str] = None, extra_secrets: Optional[Iterable[str]] = None):
        super().__init__()
        self.token_to_mask = token_to_mask
        secrets: list[str] = []
        if token_to_mask and len(token_to_mask) > 10 and token_to_mask not in _PLACEHOLDER_SECRETS:
            secrets.append(token_to_mask)
        if extra_secrets:
            for item in extra_secrets:
                if item and len(item) >= 8 and item not in _PLACEHOLDER_SECRETS and item not in secrets:
                    secrets.append(item)
        self.secrets = tuple(secrets)

    def _scrub(self, text: str) -> str:
        return redact_secrets(text, self.secrets)

    def filter(self, record: logging.LogRecord) -> bool:
        # Render arguments before redaction, including exception/object arguments.
        record.msg = self._scrub(record.getMessage())
        record.args = ()

        if isinstance(record.exc_text, str):
            record.exc_text = self._scrub(record.exc_text)
        return True


class RedactingFormatter(logging.Formatter):
    """Formatter ensuring rendered tracebacks (exc_info=True) never emit configured secrets."""

    def __init__(self, fmt: Optional[str] = None, datefmt: Optional[str] = None, secrets: Iterable[str] = ()):
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._secrets = tuple(s for s in secrets if s and len(s) >= 8 and s not in _PLACEHOLDER_SECRETS)

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        return redact_secrets(rendered, self._secrets)


def setup_logger(name: str = "music_bot", log_file: Optional[Path | str] = None) -> logging.Logger:
    """Configure and return root/application logger."""
    logger = logging.getLogger()
    if any(getattr(h, "_music_bot_handler", False) for h in logger.handlers):
        return logging.getLogger(name)

    logger.setLevel(logging.INFO)
    log_path = Path(log_file or (LOGS_DIR / "bot.log"))

    raw_gmail_pw = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    runtime_secrets = [
        s for s in (BOT_TOKEN, GMAIL_APP_PASSWORD, raw_gmail_pw, TELEGRAM_API_HASH or "",
                    os.getenv("INSTAGRAM_SESSION_ID", ""), os.getenv("YTDLP_PROXY", ""),
                    os.getenv("YOUTUBE_PROXIES", ""), os.getenv("YOUTUBE_COOKIES", ""))
        if s and len(s) >= 8 and s not in _PLACEHOLDER_SECRETS
    ]

    formatter = RedactingFormatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s:%(lineno)d]: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        secrets=runtime_secrets,
    )

    # Console Handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)

    # Rotating File Handler (10 MB per file, max 5 backup files)
    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)

    # Attach redaction filter to handlers
    redactor = RedactingFilter(
        BOT_TOKEN if BOT_TOKEN not in _PLACEHOLDER_SECRETS else None,
        extra_secrets=runtime_secrets,
    )
    console_handler.addFilter(redactor)
    file_handler.addFilter(redactor)

    console_handler._music_bot_handler = True
    file_handler._music_bot_handler = True
    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    return logging.getLogger(name)
