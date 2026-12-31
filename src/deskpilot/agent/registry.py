"""Policy-enforced tool dispatch registry for DeskPilot-AI agents."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
from typing import Any, Callable, Mapping

ToolHandler = Callable[..., Any]


class RiskLevel(IntEnum):
    """Risk classification for callable agent tools."""

    LOW = 1
    MEDIUM = 2
    HIGH = 3


@dataclass(frozen=True)
class ToolParam:
    """Metadata describing a single tool argument."""

    name: str
    param_type: type[Any]
    required: bool = True
    description: str = ""


@dataclass(frozen=True)
class ToolSpec:
    """Registration descriptor for a safe dispatchable tool."""

    name: str
    description: str
    handler: ToolHandler
    params: tuple[ToolParam, ...] = ()
    risk: RiskLevel = RiskLevel.LOW
    enabled: bool = True


@dataclass(frozen=True)
class ToolPolicy:
    """Security policy restricting which registered tools may be invoked."""

    allowlist: frozenset[str] | None = None
    denylist: frozenset[str] = frozenset()
    max_risk: RiskLevel = RiskLevel.HIGH

    def check(self, spec: ToolSpec) -> str | None:
        """Return a rejection reason if policy forbids calling spec, else None."""
        if not spec.enabled:
            return f"Tool is disabled: {spec.name}"
        if spec.name in self.denylist:
            return f"Tool is denied by policy: {spec.name}"
        if self.allowlist is not None and spec.name not in self.allowlist:
            return f"Tool is not in allowlist: {spec.name}"
        if spec.risk > self.max_risk:
            return f"Tool risk {spec.risk.name} exceeds policy limit {self.max_risk.name}"
        return None


@dataclass(frozen=True)
class ToolResult:
    """Normalized outcome of dispatching a tool call."""

    tool_name: str
    ok: bool
    output: Any = None
    error: str | None = None
    duration_ms: float = 0.0


@dataclass(frozen=True)
class AuditRecord:
    """Audit trail entry recorded for every dispatch attempt."""

    tool_name: str
    arguments: dict[str, Any]
    ok: bool
    error: str | None
    duration_ms: float
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


class SafeToolRegistry:
    """Registers, validates, authorizes, and dispatches agent tools."""

    def __init__(self, policy: ToolPolicy | None = None, *, max_audit: int = 500) -> None:
        self._policy = policy or ToolPolicy()
        self._max_audit = max(1, max_audit)
        self._tools: dict[str, ToolSpec] = {}
        self._audit: list[AuditRecord] = []

    @property
    def policy(self) -> ToolPolicy:
        """Return active tool execution policy."""
        return self._policy

    def register(self, spec: ToolSpec, *, overwrite: bool = False) -> None:
        """Register a tool descriptor."""
        name = spec.name.strip()
        if not name:
            raise ValueError("Tool name must not be empty.")
        if not overwrite and name in self._tools:
            raise ValueError(f"Tool already registered: {name}")
        self._tools[name] = spec

    def unregister(self, name: str) -> ToolSpec:
        """Remove a registered tool by name."""
        if name not in self._tools:
            raise KeyError(f"Unknown tool: {name}")
        return self._tools.pop(name)

    def get(self, name: str) -> ToolSpec:
        """Return a registered ToolSpec by name."""
        if name not in self._tools:
            raise KeyError(f"Unknown tool: {name}")
        return self._tools[name]

    def list_tools(self, *, permitted_only: bool = False) -> list[ToolSpec]:
        """List registered tools sorted by name."""
        specs = list(self._tools.values())
        if permitted_only:
            specs = [s for s in specs if self._policy.check(s) is None]
        return sorted(specs, key=lambda s: s.name)

    def describe_schemas(self) -> list[dict[str, Any]]:
        """Export lightweight tool schemas suitable for planner prompts."""
        schemas: list[dict[str, Any]] = []
        for spec in self.list_tools(permitted_only=True):
            schemas.append(
                {
                    "name": spec.name,
                    "description": spec.description,
                    "risk": spec.risk.name,
                    "params": [
                        {
                            "name": p.name,
                            "type": p.param_type.__name__,
                            "required": p.required,
                            "description": p.description,
                        }
                        for p in spec.params
                    ],
                }
            )
        return schemas

    def dispatch(self, name: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Validate, authorize, and invoke a registered tool safely."""
        args = dict(arguments or {})
        start = time.monotonic()
        spec = self._tools.get(name)
        if spec is None:
            return self._finish(name, args, start, ok=False, error=f"Unknown tool: {name}")

        policy_error = self._policy.check(spec)
        if policy_error is not None:
            return self._finish(name, args, start, ok=False, error=policy_error)

        validation_error = self._validate_args(spec, args)
        if validation_error is not None:
            return self._finish(name, args, start, ok=False, error=validation_error)

        try:
            output = spec.handler(**args)
        except Exception as exc:
            return self._finish(name, args, start, ok=False, error=f"{type(exc).__name__}: {exc}")

        return self._finish(name, args, start, ok=True, output=output)

    def audit_log(self, limit: int = 50) -> list[AuditRecord]:
        """Return recent tool dispatch audit entries."""
        return self._audit[-max(1, limit):]

    @staticmethod
    def _validate_args(spec: ToolSpec, args: Mapping[str, Any]) -> str | None:
        if not spec.params:
            return None
        declared = {p.name: p for p in spec.params}
        unknown = sorted(set(args) - set(declared))
        if unknown:
            return f"Unexpected argument(s) for {spec.name}: {', '.join(unknown)}"
        for param in spec.params:
            if param.required and param.name not in args:
                return f"Missing required argument '{param.name}' for {spec.name}"
            if param.name in args and not isinstance(args[param.name], param.param_type):
                actual = type(args[param.name]).__name__
                return (
                    f"Invalid type for '{param.name}': expected {param.param_type.__name__}, got {actual}"
                )
        return None

    def _finish(
        self,
        name: str,
        args: dict[str, Any],
        start: float,
        *,
        ok: bool,
        output: Any = None,
        error: str | None = None,
    ) -> ToolResult:
        duration_ms = round((time.monotonic() - start) * 1000.0, 2)
        self._audit.append(
            AuditRecord(
                tool_name=name,
                arguments=args,
                ok=ok,
                error=error,
                duration_ms=duration_ms,
            )
        )
        if len(self._audit) > self._max_audit:
            del self._audit[: len(self._audit) - self._max_audit]
        return ToolResult(tool_name=name, ok=ok, output=output, error=error, duration_ms=duration_ms)
