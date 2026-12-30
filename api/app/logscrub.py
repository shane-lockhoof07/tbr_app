"""Strip secrets from log output, whatever logged them.

A last line of defence: code here never logs keys on purpose, but exception
messages from HTTP libraries and SDKs can carry headers or URLs. The filter
rewrites the formatted message on every handler it is attached to.
"""

from __future__ import annotations

import logging
import re

PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bmh_[A-Za-z0-9_\-]{8,}"),  # model-hub app tokens
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/\-]{8,}=*"),
    re.compile(r"(?i)(x-api-key|api[_-]?key|authorization)(['\"]?\s*[:=]\s*['\"]?)[^\s'\",}&]{6,}"),
    re.compile(r"(/r)(/)[A-Za-z0-9\-]{16,}"),  # e-reader links
    # Our own stored ciphertexts are not secrets, but have no business in logs.
    re.compile(r"\bv\d+\.[A-Za-z0-9+/]{40,}={0,2}"),
]
MASK = "[redacted]"


def scrub(text: str) -> str:
    for pattern in PATTERNS:
        if pattern.groups >= 2:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
        else:
            text = pattern.sub(MASK, text)
    return text


class SecretScrubber(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken format string is not ours to fix here
            return True
        cleaned = scrub(message)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        if cleaned != message and isinstance(record.args, tuple):
            # uvicorn's access log formats its arguments itself, so keep them.
            record.args = tuple(scrub(a) if isinstance(a, str) else a for a in record.args)
            message = record.getMessage()
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True


def install() -> None:
    scrubber = SecretScrubber()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, SecretScrubber) for f in handler.filters):
                handler.addFilter(scrubber)
