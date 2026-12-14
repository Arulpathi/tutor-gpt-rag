"""Structured JSON logging with secret/PII redaction and request-ID context."""

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:gsk|hf|llx)_[A-Za-z0-9_\-]{8,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(postgresql(?:\+\w+)?://[^:\s]+:)[^@\s]+(@)"), r"\1[REDACTED]\2"),
    (
        re.compile(r"(?i)\b(api_key|token|secret|password|authorization)\s*[:=]\s*([^\s,;]+)"),
        r"\1=[REDACTED]",
    ),
)


def redact_sensitive_text(text: str) -> str:
    """Mask common credential and secret patterns before writing logs."""
    redacted = text
    for pattern, replacement in _REDACTION_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


class RedactingFilter(logging.Filter):
    """Logging filter that injects request_id and scrubs secret patterns."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        record.msg = redact_sensitive_text(record.getMessage())
        record.args = None
        return True


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_ctx.get()),
            "message": redact_sensitive_text(record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str = "INFO") -> None:
    """Configure structured JSON logging for the application."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())

    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    handler = logging.StreamHandler()
    handler.setLevel(level.upper())
    handler.addFilter(RedactingFilter())
    handler.setFormatter(JsonFormatter())
    root_logger.addHandler(handler)
