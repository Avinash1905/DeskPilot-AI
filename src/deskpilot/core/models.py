"""Domain models for commands, steps, tasks, and sessions in DeskPilot-AI."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    """Generate a compact prefixed identifier."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class TaskStatus(str, Enum):
    """Lifecycle states for a DeskPilot task or step."""

    PENDING = "pending"
    PLANNING = "planning"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ROLLED_BACK = "rolled_back"


class StepRisk(str, Enum):
    """Risk classification used for confirmation gating."""

    SAFE = "safe"
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    DESTRUCTIVE = "destructive"


_TERMINAL_STATUSES = frozenset({
    TaskStatus.SUCCEEDED,
    TaskStatus.FAILED,
    TaskStatus.CANCELLED,
    TaskStatus.ROLLED_BACK,
})


@dataclass(frozen=True, slots=True)
class Command:
    """Structured representation of a parsed user command."""

    raw_text: str
    intent: str
    arguments: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    source: str = "cli"
    command_id: str = field(default_factory=lambda: new_id("cmd"))
    created_at: datetime = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be within [0.0, 1.0], got {self.confidence}")
        if not self.intent.strip():
            raise ValueError("intent must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        """Serialize the command to a JSON-friendly dictionary."""
        return {
            "command_id": self.command_id,
            "raw_text": self.raw_text,
            "intent": self.intent,
            "arguments": dict(self.arguments),
            "confidence": self.confidence,
            "source": self.source,
            "created_at": self.created_at.isoformat(),
            "metadata": dict(self.metadata),
        }


@dataclass(slots=True)
class Step:
    """A single executable action within a task plan."""

    tool_name: str
    action: str
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    risk: StepRisk = StepRisk.LOW
    depends_on: list[str] = field(default_factory=list)
    step_id: str = field(default_factory=lambda: new_id("stp"))
    status: TaskStatus = TaskStatus.PENDING
    output: Any = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    reversible: bool = False
    undo_payload: dict[str, Any] | None = None

    def mark_running(self) -> None:
        """Transition this step to RUNNING."""
        self.status = TaskStatus.RUNNING
        self.started_at = utc_now()

    def mark_succeeded(self, output: Any = None) -> None:
        """Transition this step to SUCCEEDED with optional output."""
        self.status = TaskStatus.SUCCEEDED
        self.output = output
        self.error = None
        self.finished_at = utc_now()

    def mark_failed(self, error: str) -> None:
        """Transition this step to FAILED with an error message."""
        self.status = TaskStatus.FAILED
        self.error = error
        self.finished_at = utc_now()

    @property
    def duration_ms(self) -> float | None:
        """Return elapsed step execution time in milliseconds, if finished."""
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds() * 1000.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize the step to a dictionary."""
        return {
            "step_id": self.step_id,
            "tool_name": self.tool_name,
            "action": self.action,
            "params": dict(self.params),
            "description": self.description,
            "risk": self.risk.value,
            "depends_on": list(self.depends_on),
            "status": self.status.value,
            "output": self.output,
            "error": self.error,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration_ms": self.duration_ms,
            "reversible": self.reversible,
        }


@dataclass(slots=True)
class Task:
    """A user-requested unit of work composed of ordered execution steps."""

    command: Command
    steps: list[Step] = field(default_factory=list)
    task_id: str = field(default_factory=lambda: new_id("tsk"))
    status: TaskStatus = TaskStatus.PENDING
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    tags: list[str] = field(default_factory=list)
    summary: str = ""

    def add_step(self, step: Step) -> None:
        """Append a step and update the modification timestamp."""
        self.steps.append(step)
        self.updated_at = utc_now()

    def set_status(self, status: TaskStatus) -> None:
        """Transition task status and refresh updated_at."""
        self.status = status
        self.updated_at = utc_now()

    @property
    def is_terminal(self) -> bool:
        """Return True if the task has reached a terminal state."""
        return self.status in _TERMINAL_STATUSES

    @property
    def completed_steps(self) -> list[Step]:
        """Return all steps that completed successfully."""
        return [s for s in self.steps if s.status == TaskStatus.SUCCEEDED]

    @property
    def failed_steps(self) -> list[Step]:
        """Return all steps that ended in failure."""
        return [s for s in self.steps if s.status == TaskStatus.FAILED]

    @property
    def progress(self) -> float:
        """Return completion ratio in [0.0, 1.0]."""
        if not self.steps:
            return 1.0 if self.status == TaskStatus.SUCCEEDED else 0.0
        done = sum(1 for s in self.steps if s.status in _TERMINAL_STATUSES)
        return done / len(self.steps)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the task and its steps to a dictionary."""
        return {
            "task_id": self.task_id,
            "command": self.command.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
            "status": self.status.value,
            "progress": round(self.progress, 4),
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "tags": list(self.tags),
            "summary": self.summary,
        }


@dataclass(slots=True)
class Session:
    """Tracks interactive context, variables, and tasks for a DeskPilot session."""

    user: str = "local"
    session_id: str = field(default_factory=lambda: new_id("ses"))
    started_at: datetime = field(default_factory=utc_now)
    variables: dict[str, Any] = field(default_factory=dict)
    tasks: list[Task] = field(default_factory=list)
    active: bool = True

    def record_task(self, task: Task) -> None:
        """Record a task under this session."""
        self.tasks.append(task)

    def set_variable(self, name: str, value: Any) -> None:
        """Store or overwrite a session-scoped context variable."""
        if not name.strip():
            raise ValueError("Variable name cannot be empty")
        self.variables[name] = value

    def get_variable(self, name: str, default: Any = None) -> Any:
        """Retrieve a session-scoped context variable."""
        return self.variables.get(name, default)

    @property
    def last_task(self) -> Task | None:
        """Return the most recently recorded task, if any."""
        return self.tasks[-1] if self.tasks else None

    def close(self) -> None:
        """Mark this session inactive."""
        self.active = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize session metadata and task summaries."""
        return {
            "session_id": self.session_id,
            "user": self.user,
            "started_at": self.started_at.isoformat(),
            "active": self.active,
            "variables": dict(self.variables),
            "task_count": len(self.tasks),
            "task_ids": [t.task_id for t in self.tasks],
        }
