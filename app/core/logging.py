"""Structured JSON logging with strict redaction of credentials, tokens, images, and PII."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "token",
        "id_token",
        "firebase_token",
        "api_key",
        "apikey",
        "gemini_api_key",
        "deepseek_api_key",
        "secret",
        "secret_key",
        "password",
        "private_key",
        "private_key_id",
        "firebase_private_key",
        "firebase_client_email",
        "firebase_service_account_json",
        "database_url",
        "client_email",
        "client_id",
        "client_x509_cert_url",
        "service_account",
        "evidence_bytes",
        "image_bytes",
        "raw_image",
        "base64_image",
        "inline_data",
        "prompt",
        "reason",
        "email",
    }
)

SENSITIVE_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"), "[REDACTED_API_KEY]"),
    (re.compile(r"(sk-[0-9A-Za-z]{16,})"), "[REDACTED_API_KEY]"),
    (re.compile(r"(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"), "[REDACTED_JWT]"),
    (re.compile(r"(postgres(?:ql)?(?:\+\w+)?://[^:\s]+:)[^@\s]+(@)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+"), "[REDACTED_IMAGE_DATA_URI]"),
]


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, str):
        sanitized = value
        for pattern, replacement in SENSITIVE_PATTERNS:
            sanitized = pattern.sub(replacement, sanitized)
        return sanitized
    if isinstance(value, dict):
        return {
            key: ("[REDACTED]" if str(key).lower() in SENSITIVE_KEYS else _sanitize_value(val))
            for key, val in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<bytes len={len(value)} redacted>"
    return value


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with automatic redaction."""

    _RESERVED_ATTRS = frozenset(
        {
            "args",
            "asctime",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "module",
            "msecs",
            "message",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _sanitize_value(record.getMessage()),
        }

        for key, value in record.__dict__.items():
            if key in self._RESERVED_ATTRS or key.startswith("_"):
                continue
            if key.lower() in SENSITIVE_KEYS:
                payload[key] = "[REDACTED]"
            else:
                payload[key] = _sanitize_value(value)

        if record.exc_info:
            exc_type = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
            payload["exception_type"] = exc_type

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(log_level: str = "INFO") -> None:
    """Configure root and noisy third-party loggers to emit structured JSON logs."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    for noisy in ("uvicorn.access", "httpx", "httpcore", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
