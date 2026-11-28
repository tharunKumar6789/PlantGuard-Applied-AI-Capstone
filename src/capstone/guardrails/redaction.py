"""Redaction of secrets and internal details (M2 Phase 7).

redact() replaces, in any text that may reach a user, a model, an error message or a log:
- the values of environment variables whose names say they are secret (…KEY, …TOKEN, …SECRET,
  …PASSWORD), e.g. GEMINI_API_KEY's value, whatever their format;
- well-known credential formats (Google, Groq, OpenAI-style and GitHub keys, JWTs, bearer tokens);
- "password: …", "api_key=…", "token: …" style assignments;
- absolute file paths (C:\\…, C:/…, /home/…, /Users/…), which reveal internal layout.

Maintenance content (asset tags, readings such as 4.2 mm/s, costs, dates) is not affected.
install_log_redaction() applies the same function to every log record.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"
PATH = "[PATH]"
_SECRET_ENV_NAME = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?)$", re.IGNORECASE)

_CREDENTIAL_FORMATS = [
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),  # Google API key
    re.compile(r"\bgsk_[0-9A-Za-z]{20,}"),  # Groq
    re.compile(r"\bsk-(?:proj-|ant-)?[0-9A-Za-z_\-]{20,}"),  # OpenAI / Anthropic style
    re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[0-9A-Za-z_]{20,}"),  # GitHub
    re.compile(r"\bxox[abpr]-[0-9A-Za-z\-]{10,}"),  # Slack
    re.compile(r"\beyJ[0-9A-Za-z_\-]{8,}\.[0-9A-Za-z_\-]{8,}\.[0-9A-Za-z_\-]{8,}"),  # JWT
]
_BEARER = re.compile(r"(?i)\b(bearer)\s+[0-9A-Za-z._\-~+/]{16,}=*")
_ASSIGNMENT = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:api[_\- ]?key|access[_\- ]?token|auth[_\- ]?token|token|secret|password|passwd|pwd))"
    r"(\s*(?:[:=]|\bis\b)\s*)([\"']?)[^\s\"',;]{4,}"
)
_PATHS = [
    re.compile(r"\b[A-Za-z]:[\\/](?:[^\s\"'<>|*?\\/]+[\\/])*[^\s\"'<>|*?\\/]*"),  # Windows
    re.compile(r"(?<![\w.~])/(?:home|Users|usr|etc|var|opt|tmp|root|mnt|srv|proc|private)/[^\s\"'<>]*"),  # Unix
]


def _secret_env_values() -> list[str]:
    values = [v for k, v in os.environ.items() if _SECRET_ENV_NAME.search(k) and v and len(v) >= 8]
    return sorted(set(values), key=len, reverse=True)


def redact(text: str) -> str:
    """Text with secrets and internal paths replaced; other content unchanged."""
    if not isinstance(text, str) or not text:
        return text
    for value in _secret_env_values():
        text = text.replace(value, REDACTED)
    for pattern in _CREDENTIAL_FORMATS:
        text = pattern.sub(REDACTED, text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
    text = _ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}", text)
    for pattern in _PATHS:
        text = pattern.sub(PATH, text)
    return text


def redact_data(value: Any) -> Any:
    """redact() applied to every string inside nested dicts and lists (tool results, audit details)."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Mapping):
        return {k: redact_data(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_data(v) for v in value]
    return value


_installed = False


def install_log_redaction() -> None:
    """Redact every log record's message when it is created (all loggers). Safe to call repeatedly."""
    global _installed
    if _installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:  # a malformed log call: leave it to logging's own error handling
            return record
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
