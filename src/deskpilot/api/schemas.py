"""API schemas with Pydantic v2 models and pure-Python dataclass fallbacks.

Consumers can import request and response schemas unconditionally; when
``pydantic`` is installed they receive validated ``BaseModel`` classes, and
otherwise equivalent ``dataclass`` types providing ``model_dump()``.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

try:
    from pydantic import BaseModel, ConfigDict, Field

    HAS_PYDANTIC = True
except ImportError:  # pragma: no cover - optional dependency
    BaseModel = object  # type: ignore[assignment,misc]
    ConfigDict = dict  # type: ignore[assignment,misc]
    Field = None  # type: ignore[assignment,misc]
    HAS_PYDANTIC = False

RiskLevel = Literal["low", "medium", "high", "critical"]
TaskStatus = Literal["queued", "running", "waiting_approval", "completed", "failed", "cancelled"]
ApprovalStatus = Literal["pending", "approved", "denied"]


def to_dict(obj: Any) -> dict[str, Any]:
    """Serialize either a Pydantic model, dataclass, or mapping to a dict."""
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)
    raise TypeError(f"Unsupported schema object: {type(obj)!r}")


if HAS_PYDANTIC:

    class _BaseSchema(BaseModel):
        model_config = ConfigDict(extra="ignore", populate_by_name=True)

    class CommandRequest(_BaseSchema):
        text: str = Field(min_length=1, max_length=2000)
        dry_run: bool = False
        actor: str = "local-user"
        context: dict[str, Any] = Field(default_factory=dict)

    class CommandResponse(_BaseSchema):
        id: str
        text: str
        intent: str
        plan: list[str]
        risk_level: RiskLevel = "low"
        status: TaskStatus = "completed"
        requires_approval: bool = False
        approval_id: str | None = None
        output: str = ""
        created_at: float = Field(default_factory=time.time)

    class TaskCreateRequest(_BaseSchema):
        goal: str = Field(min_length=1, max_length=4000)
        max_steps: int = Field(default=8, ge=1, le=50)
        token_budget: int = Field(default=8000, ge=256, le=200000)
        actor: str = "local-user"

    class TaskResponse(_BaseSchema):
        id: str
        goal: str
        status: TaskStatus = "queued"
        steps_completed: int = 0
        max_steps: int = 8
        token_budget: int = 8000
        tokens_used: int = 0
        trace: list[dict[str, Any]] = Field(default_factory=list)
        result: str | None = None
        error: str | None = None
        created_at: float = Field(default_factory=time.time)
        updated_at: float = Field(default_factory=time.time)

    class WorkflowStepSchema(_BaseSchema):
        id: str = Field(min_length=1, max_length=64)
        action: str = Field(min_length=1, max_length=256)
        depends_on: list[str] = Field(default_factory=list)
        params: dict[str, Any] = Field(default_factory=dict)

    class WorkflowCreateRequest(_BaseSchema):
        name: str = Field(min_length=1, max_length=120)
        description: str = ""
        steps: list[WorkflowStepSchema] = Field(min_length=1)

    class WorkflowResponse(_BaseSchema):
        id: str
        name: str
        description: str = ""
        steps: list[WorkflowStepSchema] = Field(default_factory=list)
        execution_order: list[str] = Field(default_factory=list)
        created_at: float = Field(default_factory=time.time)

    class ScheduleCreateRequest(_BaseSchema):
        workflow_id: str = Field(min_length=1)
        cron: str = Field(min_length=5, max_length=100)
        enabled: bool = True
        label: str = ""

    class ScheduleResponse(_BaseSchema):
        id: str
        workflow_id: str
        cron: str
        enabled: bool = True
        label: str = ""
        last_run_at: float | None = None
        created_at: float = Field(default_factory=time.time)

    class ApprovalDecisionRequest(_BaseSchema):
        decision: Literal["approved", "denied"]
        reviewer: str = "local-admin"
        reason: str = ""

    class ApprovalResponse(_BaseSchema):
        id: str
        action: str
        risk_level: RiskLevel = "high"
        status: ApprovalStatus = "pending"
        requested_by: str = "agent"
        command_id: str | None = None
        reviewer: str | None = None
        reason: str = ""
        created_at: float = Field(default_factory=time.time)
        decided_at: float | None = None

    class SafetyPolicyUpdate(_BaseSchema):
        path_jail_root: str | None = None
        allowed_commands: list[str] | None = None
        blocked_patterns: list[str] | None = None
        require_approval_for_risk: list[RiskLevel] | None = None
        dry_run_default: bool | None = None

    class SafetyPolicyResponse(_BaseSchema):
        path_jail_root: str = "."
        allowed_commands: list[str] = Field(default_factory=list)
        blocked_patterns: list[str] = Field(default_factory=list)
        require_approval_for_risk: list[RiskLevel] = Field(default_factory=lambda: ["high", "critical"])
        dry_run_default: bool = False

    class AuditEventResponse(_BaseSchema):
        id: str
        timestamp: float
        action: str
        actor: str = "system"
        target: str = ""
        risk_level: RiskLevel = "low"
        outcome: str = "allowed"
        details: dict[str, Any] = Field(default_factory=dict)

    class NoteCreateRequest(_BaseSchema):
        title: str = Field(min_length=1, max_length=160)
        content: str = ""
        tags: list[str] = Field(default_factory=list)

    class NoteResponse(_BaseSchema):
        id: str
        title: str
        content: str = ""
        tags: list[str] = Field(default_factory=list)
        created_at: float = Field(default_factory=time.time)
        updated_at: float = Field(default_factory=time.time)

    class ErrorResponse(_BaseSchema):
        error: str
        message: str
        request_id: str | None = None

else:  # pragma: no cover - optional dependency fallback

    class _FallbackMixin:
        def model_dump(self) -> dict[str, Any]:
            return asdict(self)  # type: ignore[arg-type]

    @dataclass
    class CommandRequest(_FallbackMixin):  # type: ignore[no-redef]
        text: str
        dry_run: bool = False
        actor: str = "local-user"
        context: dict[str, Any] = field(default_factory=dict)

        def __post_init__(self) -> None:
            if not self.text or not self.text.strip():
                raise ValueError("text must be non-empty")

    @dataclass
    class CommandResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        text: str
        intent: str
        plan: list[str] = field(default_factory=list)
        risk_level: str = "low"
        status: str = "completed"
        requires_approval: bool = False
        approval_id: str | None = None
        output: str = ""
        created_at: float = field(default_factory=time.time)

    @dataclass
    class TaskCreateRequest(_FallbackMixin):  # type: ignore[no-redef]
        goal: str
        max_steps: int = 8
        token_budget: int = 8000
        actor: str = "local-user"

        def __post_init__(self) -> None:
            if not self.goal or not self.goal.strip():
                raise ValueError("goal must be non-empty")
            if self.max_steps < 1 or self.max_steps > 50:
                raise ValueError("max_steps must be between 1 and 50")

    @dataclass
    class TaskResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        goal: str
        status: str = "queued"
        steps_completed: int = 0
        max_steps: int = 8
        token_budget: int = 8000
        tokens_used: int = 0
        trace: list[dict[str, Any]] = field(default_factory=list)
        result: str | None = None
        error: str | None = None
        created_at: float = field(default_factory=time.time)
        updated_at: float = field(default_factory=time.time)

    @dataclass
    class WorkflowStepSchema(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        action: str
        depends_on: list[str] = field(default_factory=list)
        params: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class WorkflowCreateRequest(_FallbackMixin):  # type: ignore[no-redef]
        name: str
        description: str = ""
        steps: list[WorkflowStepSchema] = field(default_factory=list)

    @dataclass
    class WorkflowResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        name: str
        description: str = ""
        steps: list[WorkflowStepSchema] = field(default_factory=list)
        execution_order: list[str] = field(default_factory=list)
        created_at: float = field(default_factory=time.time)

    @dataclass
    class ScheduleCreateRequest(_FallbackMixin):  # type: ignore[no-redef]
        workflow_id: str
        cron: str
        enabled: bool = True
        label: str = ""

    @dataclass
    class ScheduleResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        workflow_id: str
        cron: str
        enabled: bool = True
        label: str = ""
        last_run_at: float | None = None
        created_at: float = field(default_factory=time.time)

    @dataclass
    class ApprovalDecisionRequest(_FallbackMixin):  # type: ignore[no-redef]
        decision: str
        reviewer: str = "local-admin"
        reason: str = ""

        def __post_init__(self) -> None:
            if self.decision not in {"approved", "denied"}:
                raise ValueError("decision must be 'approved' or 'denied'")

    @dataclass
    class ApprovalResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        action: str
        risk_level: str = "high"
        status: str = "pending"
        requested_by: str = "agent"
        command_id: str | None = None
        reviewer: str | None = None
        reason: str = ""
        created_at: float = field(default_factory=time.time)
        decided_at: float | None = None

    @dataclass
    class SafetyPolicyUpdate(_FallbackMixin):  # type: ignore[no-redef]
        path_jail_root: str | None = None
        allowed_commands: list[str] | None = None
        blocked_patterns: list[str] | None = None
        require_approval_for_risk: list[str] | None = None
        dry_run_default: bool | None = None

    @dataclass
    class SafetyPolicyResponse(_FallbackMixin):  # type: ignore[no-redef]
        path_jail_root: str = "."
        allowed_commands: list[str] = field(default_factory=list)
        blocked_patterns: list[str] = field(default_factory=list)
        require_approval_for_risk: list[str] = field(default_factory=lambda: ["high", "critical"])
        dry_run_default: bool = False

    @dataclass
    class AuditEventResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        timestamp: float
        action: str
        actor: str = "system"
        target: str = ""
        risk_level: str = "low"
        outcome: str = "allowed"
        details: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class NoteCreateRequest(_FallbackMixin):  # type: ignore[no-redef]
        title: str
        content: str = ""
        tags: list[str] = field(default_factory=list)

    @dataclass
    class NoteResponse(_FallbackMixin):  # type: ignore[no-redef]
        id: str
        title: str
        content: str = ""
        tags: list[str] = field(default_factory=list)
        created_at: float = field(default_factory=time.time)
        updated_at: float = field(default_factory=time.time)

    @dataclass
    class ErrorResponse(_FallbackMixin):  # type: ignore[no-redef]
        error: str
        message: str
        request_id: str | None = None


__all__ = [
    "ApprovalDecisionRequest",
    "ApprovalResponse",
    "AuditEventResponse",
    "CommandRequest",
    "CommandResponse",
    "ErrorResponse",
    "HAS_PYDANTIC",
    "NoteCreateRequest",
    "NoteResponse",
    "SafetyPolicyResponse",
    "SafetyPolicyUpdate",
    "ScheduleCreateRequest",
    "ScheduleResponse",
    "TaskCreateRequest",
    "TaskResponse",
    "WorkflowCreateRequest",
    "WorkflowResponse",
    "WorkflowStepSchema",
    "to_dict",
]
