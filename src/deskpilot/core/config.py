"""Typed settings and environment-driven configuration for DeskPilot-AI."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

ENV_PREFIX = "DESKPILOT_"
VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
VALID_ENVIRONMENTS = frozenset({"development", "staging", "production", "test"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _parse_bool(raw: str, key: str) -> bool:
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ValueError(f"Invalid boolean value for {key}: {raw!r}")


def _parse_int(raw: str, key: str, minimum: int | None = None) -> int:
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid integer value for {key}: {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {value}")
    return value


def _parse_float(raw: str, key: str, minimum: float | None = None) -> float:
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid float value for {key}: {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {value}")
    return value


def _parse_tuple(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True, slots=True)
class LogSettings:
    """Logging output configuration."""

    level: str = "INFO"
    json_format: bool = False
    include_correlation_id: bool = True
    log_file: Path | None = None

    def validate(self) -> None:
        """Validate log configuration invariants."""
        if self.level.upper() not in VALID_LOG_LEVELS:
            raise ValueError(f"Unsupported log level: {self.level!r}")


@dataclass(frozen=True, slots=True)
class SafetySettings:
    """Sandboxing and confirmation policy settings."""

    sandbox_root: Path = field(default_factory=lambda: Path.home() / "deskpilot_workspace")
    allow_symlinks: bool = False
    require_confirmation: bool = True
    max_file_size_bytes: int = 25 * 1024 * 1024
    max_batch_items: int = 500
    blocked_extensions: tuple[str, ...] = (".exe", ".dll", ".bat", ".ps1", ".sh")

    def validate(self) -> None:
        """Validate safety constraints."""
        if self.max_file_size_bytes <= 0:
            raise ValueError("max_file_size_bytes must be positive")
        if self.max_batch_items <= 0:
            raise ValueError("max_batch_items must be positive")


@dataclass(frozen=True, slots=True)
class ExecutionSettings:
    """Runtime execution, timeout, and retry settings."""

    default_timeout_seconds: float = 30.0
    max_retries: int = 3
    retry_base_delay_seconds: float = 0.25
    dry_run: bool = False
    max_history_entries: int = 1000
    history_file: Path | None = None

    def validate(self) -> None:
        """Validate execution constraints."""
        if self.default_timeout_seconds <= 0:
            raise ValueError("default_timeout_seconds must be positive")
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if self.retry_base_delay_seconds < 0:
            raise ValueError("retry_base_delay_seconds cannot be negative")
        if self.max_history_entries <= 0:
            raise ValueError("max_history_entries must be positive")


@dataclass(frozen=True, slots=True)
class TelemetrySettings:
    """Metrics and tracing export settings."""

    enabled: bool = True
    service_name: str = "deskpilot"
    sample_rate: float = 1.0
    max_spans: int = 2000

    def validate(self) -> None:
        """Validate telemetry constraints."""
        if not 0.0 <= self.sample_rate <= 1.0:
            raise ValueError("sample_rate must be between 0.0 and 1.0")
        if self.max_spans <= 0:
            raise ValueError("max_spans must be positive")
        if not self.service_name.strip():
            raise ValueError("service_name must be non-empty")


@dataclass(frozen=True, slots=True)
class Settings:
    """Top-level immutable configuration container for DeskPilot-AI."""

    environment: str = "development"
    data_dir: Path = field(default_factory=lambda: Path.home() / ".deskpilot")
    log: LogSettings = field(default_factory=LogSettings)
    safety: SafetySettings = field(default_factory=SafetySettings)
    execution: ExecutionSettings = field(default_factory=ExecutionSettings)
    telemetry: TelemetrySettings = field(default_factory=TelemetrySettings)

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Validate all configuration sections."""
        if self.environment not in VALID_ENVIRONMENTS:
            raise ValueError(f"Unsupported environment: {self.environment!r}")
        self.log.validate()
        self.safety.validate()
        self.execution.validate()
        self.telemetry.validate()

    def to_dict(self) -> dict[str, Any]:
        """Serialize settings into a JSON-compatible dictionary."""
        return {
            "environment": self.environment,
            "data_dir": str(self.data_dir),
            "log": {
                "level": self.log.level,
                "json_format": self.log.json_format,
                "include_correlation_id": self.log.include_correlation_id,
                "log_file": str(self.log.log_file) if self.log.log_file else None,
            },
            "safety": {
                "sandbox_root": str(self.safety.sandbox_root),
                "allow_symlinks": self.safety.allow_symlinks,
                "require_confirmation": self.safety.require_confirmation,
                "max_file_size_bytes": self.safety.max_file_size_bytes,
                "max_batch_items": self.safety.max_batch_items,
                "blocked_extensions": list(self.safety.blocked_extensions),
            },
            "execution": {
                "default_timeout_seconds": self.execution.default_timeout_seconds,
                "max_retries": self.execution.max_retries,
                "retry_base_delay_seconds": self.execution.retry_base_delay_seconds,
                "dry_run": self.execution.dry_run,
                "max_history_entries": self.execution.max_history_entries,
                "history_file": str(self.execution.history_file) if self.execution.history_file else None,
            },
            "telemetry": {
                "enabled": self.telemetry.enabled,
                "service_name": self.telemetry.service_name,
                "sample_rate": self.telemetry.sample_rate,
                "max_spans": self.telemetry.max_spans,
            },
        }

    def with_overrides(self, **kwargs: Any) -> Settings:
        """Return a validated copy with top-level field overrides."""
        return replace(self, **kwargs)


def _apply_json(settings: Settings, data: Mapping[str, Any]) -> Settings:
    log_data = data.get("log", {})
    safety_data = data.get("safety", {})
    exec_data = data.get("execution", {})
    tel_data = data.get("telemetry", {})

    log = LogSettings(
        level=str(log_data.get("level", settings.log.level)).upper(),
        json_format=bool(log_data.get("json_format", settings.log.json_format)),
        include_correlation_id=bool(log_data.get("include_correlation_id", settings.log.include_correlation_id)),
        log_file=Path(log_data["log_file"]) if log_data.get("log_file") else settings.log.log_file,
    )
    safety = SafetySettings(
        sandbox_root=Path(safety_data["sandbox_root"]) if safety_data.get("sandbox_root") else settings.safety.sandbox_root,
        allow_symlinks=bool(safety_data.get("allow_symlinks", settings.safety.allow_symlinks)),
        require_confirmation=bool(safety_data.get("require_confirmation", settings.safety.require_confirmation)),
        max_file_size_bytes=int(safety_data.get("max_file_size_bytes", settings.safety.max_file_size_bytes)),
        max_batch_items=int(safety_data.get("max_batch_items", settings.safety.max_batch_items)),
        blocked_extensions=tuple(safety_data.get("blocked_extensions", settings.safety.blocked_extensions)),
    )
    execution = ExecutionSettings(
        default_timeout_seconds=float(exec_data.get("default_timeout_seconds", settings.execution.default_timeout_seconds)),
        max_retries=int(exec_data.get("max_retries", settings.execution.max_retries)),
        retry_base_delay_seconds=float(exec_data.get("retry_base_delay_seconds", settings.execution.retry_base_delay_seconds)),
        dry_run=bool(exec_data.get("dry_run", settings.execution.dry_run)),
        max_history_entries=int(exec_data.get("max_history_entries", settings.execution.max_history_entries)),
        history_file=Path(exec_data["history_file"]) if exec_data.get("history_file") else settings.execution.history_file,
    )
    telemetry = TelemetrySettings(
        enabled=bool(tel_data.get("enabled", settings.telemetry.enabled)),
        service_name=str(tel_data.get("service_name", settings.telemetry.service_name)),
        sample_rate=float(tel_data.get("sample_rate", settings.telemetry.sample_rate)),
        max_spans=int(tel_data.get("max_spans", settings.telemetry.max_spans)),
    )
    return Settings(
        environment=str(data.get("environment", settings.environment)),
        data_dir=Path(data["data_dir"]) if data.get("data_dir") else settings.data_dir,
        log=log,
        safety=safety,
        execution=execution,
        telemetry=telemetry,
    )


def _apply_env(settings: Settings, env: Mapping[str, str], prefix: str = ENV_PREFIX) -> Settings:
    def get(name: str) -> str | None:
        return env.get(f"{prefix}{name}")

    log = LogSettings(
        level=(get("LOG_LEVEL") or settings.log.level).upper(),
        json_format=_parse_bool(v, "LOG_JSON") if (v := get("LOG_JSON")) is not None else settings.log.json_format,
        include_correlation_id=(
            _parse_bool(v, "LOG_CORRELATION")
            if (v := get("LOG_CORRELATION")) is not None
            else settings.log.include_correlation_id
        ),
        log_file=Path(v) if (v := get("LOG_FILE")) else settings.log.log_file,
    )
    safety = SafetySettings(
        sandbox_root=Path(v) if (v := get("SANDBOX_ROOT")) else settings.safety.sandbox_root,
        allow_symlinks=(
            _parse_bool(v, "ALLOW_SYMLINKS") if (v := get("ALLOW_SYMLINKS")) is not None else settings.safety.allow_symlinks
        ),
        require_confirmation=(
            _parse_bool(v, "REQUIRE_CONFIRMATION")
            if (v := get("REQUIRE_CONFIRMATION")) is not None
            else settings.safety.require_confirmation
        ),
        max_file_size_bytes=(
            _parse_int(v, "MAX_FILE_SIZE_BYTES", 1)
            if (v := get("MAX_FILE_SIZE_BYTES")) is not None
            else settings.safety.max_file_size_bytes
        ),
        max_batch_items=(
            _parse_int(v, "MAX_BATCH_ITEMS", 1)
            if (v := get("MAX_BATCH_ITEMS")) is not None
            else settings.safety.max_batch_items
        ),
        blocked_extensions=(
            _parse_tuple(v) if (v := get("BLOCKED_EXTENSIONS")) is not None else settings.safety.blocked_extensions
        ),
    )
    execution = ExecutionSettings(
        default_timeout_seconds=(
            _parse_float(v, "TIMEOUT_SECONDS", 0.001)
            if (v := get("TIMEOUT_SECONDS")) is not None
            else settings.execution.default_timeout_seconds
        ),
        max_retries=(
            _parse_int(v, "MAX_RETRIES", 0) if (v := get("MAX_RETRIES")) is not None else settings.execution.max_retries
        ),
        retry_base_delay_seconds=(
            _parse_float(v, "RETRY_BASE_DELAY", 0.0)
            if (v := get("RETRY_BASE_DELAY")) is not None
            else settings.execution.retry_base_delay_seconds
        ),
        dry_run=_parse_bool(v, "DRY_RUN") if (v := get("DRY_RUN")) is not None else settings.execution.dry_run,
        max_history_entries=(
            _parse_int(v, "MAX_HISTORY", 1) if (v := get("MAX_HISTORY")) is not None else settings.execution.max_history_entries
        ),
        history_file=Path(v) if (v := get("HISTORY_FILE")) else settings.execution.history_file,
    )
    telemetry = TelemetrySettings(
        enabled=(
            _parse_bool(v, "TELEMETRY_ENABLED")
            if (v := get("TELEMETRY_ENABLED")) is not None
            else settings.telemetry.enabled
        ),
        service_name=get("SERVICE_NAME") or settings.telemetry.service_name,
        sample_rate=(
            _parse_float(v, "TELEMETRY_SAMPLE_RATE", 0.0)
            if (v := get("TELEMETRY_SAMPLE_RATE")) is not None
            else settings.telemetry.sample_rate
        ),
        max_spans=(
            _parse_int(v, "TELEMETRY_MAX_SPANS", 1)
            if (v := get("TELEMETRY_MAX_SPANS")) is not None
            else settings.telemetry.max_spans
        ),
    )
    return Settings(
        environment=(get("ENV") or settings.environment).lower(),
        data_dir=Path(v) if (v := get("DATA_DIR")) else settings.data_dir,
        log=log,
        safety=safety,
        execution=execution,
        telemetry=telemetry,
    )


def load_settings(
    config_file: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    prefix: str = ENV_PREFIX,
) -> Settings:
    """Load validated settings from defaults, optional JSON file, and environment."""
    settings = Settings()
    if config_file is not None:
        path = Path(config_file)
        if not path.is_file():
            raise FileNotFoundError(f"Configuration file not found: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Configuration JSON root must be an object")
        settings = _apply_json(settings, payload)
    source_env = os.environ if env is None else env
    return _apply_env(settings, source_env, prefix=prefix)
