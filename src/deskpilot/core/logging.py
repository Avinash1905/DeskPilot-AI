"""Structured logging with correlation context and secret redaction."""

from __future__ import annotations

import json
import logging
import sys
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_correlation_id_var: ContextVar[str | None] = ContextVar("deskpilot_correlation_id", default=None)
_context_fields_var: ContextVar[dict[str, Any]] = ContextVar("deskpilot_context_fields", default={})

DEFAULT_REDACTED_KEYS = frozenset({
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "private_key",
})

_STANDARD_RECORD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys())


def get_correlation_id() -> str | None:
    """Return the active correlation ID for the current execution context."""
    return _correlation_id_var.get()


def set_correlation_id(correlation_id: str | None) -> None:
    """Set the correlation ID in the current execution context."""
    _correlation_id_var.set(correlation_id)


def new_correlation_id() -> str:
    """Generate a new correlation identifier."""
    return f"cor_{uuid.uuid4().hex[:16]}"


@contextmanager
def correlation_context(
    correlation_id: str | None = None,
    **fields: Any,
) -> Iterator[str]:
    """Bind a correlation ID and extra structured fields for the duration of a block."""
    cid = correlation_id or get_correlation_id() or new_correlation_id()
    cid_token = _correlation_id_var.set(cid)
    merged = dict(_context_fields_var.get())
    merged.update(fields)
    fields_token = _context_fields_var.set(merged)
    try:
        yield cid
    finally:
        _correlation_id_var.reset(cid_token)
        _context_fields_var.reset(fields_token)


def redact_value(value: Any, sensitive_keys: frozenset[str] = DEFAULT_REDACTED_KEYS) -> Any:
    """Recursively redact sensitive keys from mappings and lists."""
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in sensitive_keys:
                sanitized[key_str] = "***REDACTED***"
            else:
                sanitized[key_str] = redact_value(v, sensitive_keys)
        return sanitized
    if isinstance(value, list):
        return [redact_value(item, sensitive_keys) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item, sensitive_keys) for item in value)
    return value


class CorrelationFilter(logging.Filter):
    """Injects correlation_id and bound context fields into each LogRecord."""

    def __init__(self, include_correlation_id: bool = True) -> None:
        super().__init__()
        self.include_correlation_id = include_correlation_id

    def filter(self, record: logging.LogRecord) -> bool:
        if self.include_correlation_id:
            record.correlation_id = get_correlation_id() or "-"
        else:
            record.correlation_id = None
        record.context_fields = dict(_context_fields_var.get())
        return True


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects."""

    def __init__(self, sensitive_keys: frozenset[str] = DEFAULT_REDACTED_KEYS) -> None:
        super().__init__()
        self.sensitive_keys = sensitive_keys

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        cid = getattr(record, "correlation_id", None)
        if cid:
            payload["correlation_id"] = cid
        ctx = getattr(record, "context_fields", None)
        if ctx:
            payload["context"] = redact_value(ctx, self.sensitive_keys)
        extras = {
            k: v
            for k, v in record.__dict__.items()
            if k not in _STANDARD_RECORD_ATTRS and k not in {"correlation_id", "context_fields", "message"}
        }
        if extras:
            payload["extra"] = redact_value(extras, self.sensitive_keys)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    """Compact human-readable formatter with optional correlation ID."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        cid = getattr(record, "correlation_id", None)
        cid_part = f" [{cid}]" if cid else ""
        base = f"{ts} {record.levelname:<7} {record.name}{cid_part}: {record.getMessage()}"
        ctx = getattr(record, "context_fields", None)
        if ctx:
            redacted = redact_value(ctx)
            pairs = " ".join(f"{k}={v!r}" for k, v in sorted(redacted.items()))
            base = f"{base} | {pairs}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


@dataclass(frozen=True, slots=True)
class LoggingHandle:
    """Handle exposing configured root package logger and handlers."""

    logger: logging.Logger
    handlers: tuple[logging.Handler, ...]

    def close(self) -> None:
        """Detach and close all configured handlers."""
        for handler in self.handlers:
            self.logger.removeHandler(handler)
            handler.close()


def configure_logging(
    *,
    level: str = "INFO",
    json_format: bool = False,
    include_correlation_id: bool = True,
    log_file: Path | str | None = None,
    logger_name: str = "deskpilot",
    stream: Any = None,
) -> LoggingHandle:
    """Configure structured logging for DeskPilot-AI and return a cleanup handle."""
    logger = logging.getLogger(logger_name)
    logger.setLevel(level.upper())
    logger.propagate = False

    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    formatter: logging.Formatter = JsonFormatter() if json_format else ConsoleFormatter()
    corr_filter = CorrelationFilter(include_correlation_id=include_correlation_id)

    handlers: list[logging.Handler] = []
    console = logging.StreamHandler(stream if stream is not None else sys.stderr)
    console.setFormatter(formatter)
    console.addFilter(corr_filter)
    logger.addHandler(console)
    handlers.append(console)

    if log_file is not None:
        target = Path(log_file)
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(target, encoding="utf-8")
        file_handler.setFormatter(JsonFormatter())
        file_handler.addFilter(corr_filter)
        logger.addHandler(file_handler)
        handlers.append(file_handler)

    return LoggingHandle(logger=logger, handlers=tuple(handlers))


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the deskpilot namespace."""
    if name.startswith("deskpilot"):
        return logging.getLogger(name)
    return logging.getLogger(f"deskpilot.{name}")
