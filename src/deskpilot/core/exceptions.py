"""Structured exception hierarchy for DeskPilot-AI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ErrorSeverity(str, Enum):
    """Severity classification for structured DeskPilot errors."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True, slots=True)
class ErrorRecord:
    """Serializable view of a structured exception."""

    code: str
    message: str
    severity: ErrorSeverity
    retryable: bool
    context: dict[str, Any] = field(default_factory=dict)
    cause: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity.value,
            "retryable": self.retryable,
            "context": dict(self.context),
            "cause": self.cause,
        }


class DeskPilotError(Exception):
    """Base exception for all DeskPilot-AI domain errors."""

    default_code: str = "DESKPILOT_ERROR"
    default_severity: ErrorSeverity = ErrorSeverity.MEDIUM
    default_retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        severity: ErrorSeverity | None = None,
        retryable: bool | None = None,
        context: dict[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.severity = severity or self.default_severity
        self.retryable = self.default_retryable if retryable is None else retryable
        self.context: dict[str, Any] = dict(context) if context else {}
        if cause is not None:
            self.__cause__ = cause

    def with_context(self, **extra: Any) -> DeskPilotError:
        """Attach additional contextual metadata and return self."""
        self.context.update(extra)
        return self

    def to_record(self) -> ErrorRecord:
        """Convert this exception into a serializable ErrorRecord."""
        cause_text = f"{type(self.__cause__).__name__}: {self.__cause__}" if self.__cause__ else None
        return ErrorRecord(
            code=self.code,
            message=self.message,
            severity=self.severity,
            retryable=self.retryable,
            context=dict(self.context),
            cause=cause_text,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize error details for logging or IPC responses."""
        return self.to_record().to_dict()

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(code={self.code!r}, message={self.message!r}, "
            f"severity={self.severity.value!r}, retryable={self.retryable!r})"
        )


class ConfigurationError(DeskPilotError):
    """Raised when configuration values are missing or invalid."""

    default_code = "CONFIG_ERROR"
    default_severity = ErrorSeverity.HIGH


class ValidationError(DeskPilotError):
    """Raised when user or internal inputs fail schema validation."""

    default_code = "VALIDATION_ERROR"
    default_severity = ErrorSeverity.LOW


class CommandParseError(DeskPilotError):
    """Raised when a raw command cannot be parsed into a structured action."""

    default_code = "COMMAND_PARSE_ERROR"
    default_severity = ErrorSeverity.LOW


class IntentClassificationError(CommandParseError):
    """Raised when intent classification fails or falls below threshold."""

    default_code = "INTENT_CLASSIFICATION_ERROR"


class SlotExtractionError(CommandParseError):
    """Raised when required command slots cannot be extracted or coerced."""

    default_code = "SLOT_EXTRACTION_ERROR"


class PlanningError(DeskPilotError):
    """Raised when building or validating an execution plan fails."""

    default_code = "PLANNING_ERROR"
    default_severity = ErrorSeverity.MEDIUM


class PluginError(DeskPilotError):
    """Raised for plugin registration or dependency resolution failures."""

    default_code = "PLUGIN_ERROR"
    default_severity = ErrorSeverity.HIGH


class PluginNotFoundError(PluginError):
    """Raised when looking up an unregistered plugin or service."""

    default_code = "PLUGIN_NOT_FOUND"
    default_severity = ErrorSeverity.MEDIUM


class ToolExecutionError(DeskPilotError):
    """Raised when a desktop tool fails during execution."""

    default_code = "TOOL_EXECUTION_ERROR"
    default_severity = ErrorSeverity.MEDIUM


class SandboxViolationError(ToolExecutionError):
    """Raised when an operation attempts to escape sandbox constraints."""

    default_code = "SANDBOX_VIOLATION"
    default_severity = ErrorSeverity.CRITICAL
    default_retryable = False


class PermissionDeniedError(ToolExecutionError):
    """Raised when an action lacks explicit permission or confirmation."""

    default_code = "PERMISSION_DENIED"
    default_severity = ErrorSeverity.HIGH


class ToolTimeoutError(ToolExecutionError):
    """Raised when a tool invocation exceeds its configured timeout."""

    default_code = "TOOL_TIMEOUT"
    default_retryable = True


class ResourceNotFoundError(ToolExecutionError):
    """Raised when a target file, window, or resource cannot be found."""

    default_code = "RESOURCE_NOT_FOUND"
    default_severity = ErrorSeverity.LOW


class TransientError(DeskPilotError):
    """Raised for temporary failures safe to retry with backoff."""

    default_code = "TRANSIENT_ERROR"
    default_retryable = True


class CircuitBreakerOpenError(TransientError):
    """Raised when a call is rejected because a circuit breaker is open."""

    default_code = "CIRCUIT_BREAKER_OPEN"
    default_severity = ErrorSeverity.HIGH
    default_retryable = True


class CacheError(DeskPilotError):
    """Raised when cache serialization or backend operations fail."""

    default_code = "CACHE_ERROR"
    default_severity = ErrorSeverity.LOW


class MacroError(DeskPilotError):
    """Raised when recording, loading, or validating a macro fails."""

    default_code = "MACRO_ERROR"
    default_severity = ErrorSeverity.LOW


def is_retryable_error(exc: BaseException) -> bool:
    """Return True if the given exception is classified as retryable."""
    if isinstance(exc, DeskPilotError):
        return exc.retryable
    return isinstance(exc, (TimeoutError, ConnectionError, InterruptedError))


def format_error_chain(exc: BaseException) -> list[dict[str, Any]]:
    """Flatten an exception and its causal chain into structured records."""
    chain: list[dict[str, Any]] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, DeskPilotError):
            chain.append(current.to_dict())
        else:
            chain.append(
                {
                    "code": type(current).__name__.upper(),
                    "message": str(current),
                    "severity": ErrorSeverity.MEDIUM.value,
                    "retryable": is_retryable_error(current),
                    "context": {},
                    "cause": None,
                }
            )
        current = current.__cause__ or current.__context__
    return chain
