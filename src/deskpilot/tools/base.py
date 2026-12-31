"""Tool protocol, parameter/action schemas, execution context, and results."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from deskpilot.core.exceptions import ToolExecutionError, ValidationError
from deskpilot.core.models import StepRisk

_TYPE_MAP: dict[str, tuple[type[Any], ...]] = {
    "str": (str,),
    "string": (str,),
    "int": (int,),
    "float": (int, float),
    "bool": (bool,),
    "list": (list, tuple),
    "dict": (dict,),
    "any": (object,),
}


@dataclass(frozen=True, slots=True)
class ToolParamSchema:
    """Validation specification for a single tool action parameter."""

    name: str
    param_type: str = "string"
    required: bool = False
    default: Any = None
    description: str = ""
    choices: tuple[Any, ...] = ()

    def validate(self, value: Any) -> Any:
        """Validate type and choice constraints for a parameter value."""
        expected = _TYPE_MAP.get(self.param_type.lower())
        if expected is None:
            raise ValidationError(f"Unknown param_type '{self.param_type}' on parameter '{self.name}'")
        if self.param_type.lower() in {"int", "float"} and isinstance(value, bool):
            raise ValidationError(f"Parameter '{self.name}' expects {self.param_type}, got bool")
        if not isinstance(value, expected):
            raise ValidationError(
                f"Parameter '{self.name}' expects {self.param_type}, got {type(value).__name__}"
            )
        if self.choices and value not in self.choices:
            raise ValidationError(
                f"Parameter '{self.name}' value {value!r} must be one of {self.choices}"
            )
        return value


@dataclass(frozen=True, slots=True)
class ToolActionSchema:
    """Schema describing one action supported by a tool."""

    name: str
    description: str
    params: tuple[ToolParamSchema, ...] = ()
    risk: StepRisk = StepRisk.LOW
    reversible: bool = False

    def validate_params(self, raw_params: Mapping[str, Any] | None) -> dict[str, Any]:
        """Apply defaults and validate parameter mappings against this schema."""
        supplied = dict(raw_params) if raw_params else {}
        validated: dict[str, Any] = {}
        known = {p.name for p in self.params}
        unknown = sorted(set(supplied) - known)
        if unknown:
            raise ValidationError(
                f"Unknown parameters for action '{self.name}': {', '.join(unknown)}",
                context={"action": self.name, "unknown_params": unknown},
            )
        for spec in self.params:
            if spec.name in supplied and supplied[spec.name] is not None:
                validated[spec.name] = spec.validate(supplied[spec.name])
            elif spec.default is not None:
                validated[spec.name] = spec.default
            elif spec.required:
                raise ValidationError(
                    f"Missing required parameter '{spec.name}' for action '{self.name}'",
                    context={"action": self.name, "param": spec.name},
                )
        return validated


@dataclass(frozen=True, slots=True)
class ToolSchema:
    """Top-level descriptor and action registry for a DeskPilot tool."""

    name: str
    version: str
    description: str
    actions: tuple[ToolActionSchema, ...]

    def action(self, action_name: str) -> ToolActionSchema:
        """Look up an action schema by name."""
        for item in self.actions:
            if item.name == action_name:
                return item
        raise ValidationError(f"Tool '{self.name}' does not support action '{action_name}'")

    def to_dict(self) -> dict[str, Any]:
        """Serialize schema metadata for help, CLI, or MCP export."""
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "actions": [
                {
                    "name": a.name,
                    "description": a.description,
                    "risk": a.risk.value,
                    "reversible": a.reversible,
                    "params": [
                        {
                            "name": p.name,
                            "type": p.param_type,
                            "required": p.required,
                            "default": p.default,
                            "description": p.description,
                            "choices": list(p.choices),
                        }
                        for p in a.params
                    ],
                }
                for a in self.actions
            ],
        }


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Runtime context passed into every tool invocation."""

    sandbox_root: Path
    dry_run: bool = False
    allow_symlinks: bool = False
    max_file_size_bytes: int = 25 * 1024 * 1024
    correlation_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Normalized outcome returned by tool executions."""

    success: bool
    tool_name: str
    action: str
    data: Any = None
    error: str | None = None
    duration_ms: float = 0.0
    dry_run: bool = False
    undo_payload: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "tool_name": self.tool_name,
            "action": self.action,
            "data": self.data,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 3),
            "dry_run": self.dry_run,
            "undo_payload": self.undo_payload,
        }


@runtime_checkable
class Tool(Protocol):
    """Protocol implemented by all DeskPilot automation tools."""

    @property
    def schema(self) -> ToolSchema:
        """Return the tool's declarative schema."""
        ...

    def execute(
        self,
        action: str,
        params: Mapping[str, Any] | None = None,
        context: ToolContext | None = None,
    ) -> ToolResult:
        """Execute a named action with validated parameters."""
        ...


class BaseTool(ABC):
    """Abstract base tool handling schema validation, timing, and error capture."""

    def __init__(self, tool_schema: ToolSchema) -> None:
        self._schema = tool_schema

    @property
    def schema(self) -> ToolSchema:
        return self._schema

    def execute(
        self,
        action: str,
        params: Mapping[str, Any] | None = None,
        context: ToolContext | None = None,
    ) -> ToolResult:
        ctx = context or ToolContext(sandbox_root=Path.cwd())
        start = time.perf_counter_ns()
        try:
            action_schema = self._schema.action(action)
            validated = action_schema.validate_params(params)
            data, undo_payload = self._dispatch(action, validated, ctx)
            elapsed = (time.perf_counter_ns() - start) / 1_000_000.0
            return ToolResult(
                success=True,
                tool_name=self._schema.name,
                action=action,
                data=data,
                duration_ms=elapsed,
                dry_run=ctx.dry_run,
                undo_payload=undo_payload,
            )
        except (ValidationError, ToolExecutionError) as exc:
            elapsed = (time.perf_counter_ns() - start) / 1_000_000.0
            return ToolResult(
                success=False,
                tool_name=self._schema.name,
                action=action,
                error=exc.message,
                duration_ms=elapsed,
                dry_run=ctx.dry_run,
            )

    @abstractmethod
    def _dispatch(
        self,
        action: str,
        params: dict[str, Any],
        context: ToolContext,
    ) -> tuple[Any, dict[str, Any] | None]:
        """Perform the validated action and return `(data, undo_payload)`."""
