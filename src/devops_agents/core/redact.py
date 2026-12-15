"""Mask secrets before any text leaves the machine.

Logs, events and plans are sent to the model only after this pass. It is a
safety net, not a guarantee: keep secrets out of logs in the first place.
"""

from __future__ import annotations

import re
from typing import Any

MASK = "***REDACTED***"

_PATTERNS = [
    # key=value and key: value pairs with secret-looking keys
    re.compile(
        r"(?i)\b([\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|"
        r"client[_-]?secret|sas|connectionstring)[\w.-]*)(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;\"']+)"
    ),
    # Authorization headers
    re.compile(r"(?i)\b(bearer)(\s+)([A-Za-z0-9._~+/=-]{8,})"),
    # Azure storage / service bus account keys inside connection strings
    re.compile(r"(?i)\b(AccountKey|SharedAccessKey)(=)([^;\s]+)"),
]
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b")
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S
)


def redact_text(text: str) -> str:
    text = _PRIVATE_KEY.sub(MASK, text)
    text = _JWT.sub(MASK, text)
    for pattern in _PATTERNS:
        text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
    return text


def redact(value: Any) -> Any:
    """Recursively redact strings inside dicts and lists."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value
