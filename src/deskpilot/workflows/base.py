"""Core workflow DSL schema, execution context, and step executor abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid


class WorkflowError(Exception):
    """Base exception raised by the workflow subsystem."""


class WorkflowValidationError(WorkflowError):
    """Raised when a workflow definition fails structural or semantic validation."""


class WorkflowExecutionError(WorkflowError):
    """Raised when executing a workflow step or run fails unrecoverably."""


class WorkflowStatus(str, Enum):
    """Lifecycle states for a workflow execution run."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PARTIAL = "partial"


class StepStatus(str, Enum):
    """Lifecycle states for an individual workflow step execution."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    RETRYING = "retrying"


class StepType(str, Enum):
    """Supported workflow node types within the DeskPilot DSL."""

    ACTION = "action"
    SHELL = "shell"
    SCRIPT = "script"
    CONDITION = "condition"
    LOOP = "loop"
    WEBHOOK = "webhook"
    NOTIFY = "notify"
    WAIT = "wait"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class WorkflowStep:
    """Single executable node in a workflow DAG."""

    step_id: str
    name: str
    step_type: StepType = StepType.ACTION
    action: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    timeout_seconds: float = 60.0
    max_retries: int = 0
    continue_on_error: bool = False
    description: str = ""
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize the step definition into a JSON-compatible dictionary."""
        return {
            "step_id": self.step_id,
            "name": self.name,
            "step_type": self.step_type.value,
            "action": self.action,
            "params": dict(self.params),
            "depends_on": list(self.depends_on),
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "continue_on_error": self.continue_on_error,
            "description": self.description,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkflowStep:
        """Deserialize a step definition from a dictionary."""
        return cls(
            step_id=str(data["step_id"]),
            name=str(data.get("name", data["step_id"])),
            step_type=StepType(data.get("step_type", StepType.ACTION.value)),
            action=str(data.get("action", "")),
            params=dict(data.get("params", {})),
            depends_on=list(data.get("depends_on", [])),
            timeout_seconds=float(data.get("timeout_seconds", 60.0)),
            max_retries=int(data.get("max_retries", 0)),
            continue_on_error=bool(data.get("continue_on_error", False)),
            description=str(data.get("description", "")),
            tags=tuple(data.get("tags", ())),
        )


@dataclass(frozen=True, slots=True)
class WorkflowEdge:
    """Directed dependency edge connecting two workflow steps."""

    source: str
    target: str
    condition: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the edge into a JSON-compatible dictionary."""
        return {"source": self.source, "target": self.target, "condition": self.condition}


@dataclass(slots=True)
class WorkflowDefinition:
    """Declarative specification of an executable DeskPilot workflow."""

    workflow_id: str
    name: str
    steps: list[WorkflowStep]
    version: str = "1.0.0"
    description: str = ""
    edges: list[WorkflowEdge] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def get_step(self, step_id: str) -> WorkflowStep | None:
        """Return the step matching ``step_id`` or ``None`` if absent."""
        for step in self.steps:
            if step.step_id == step_id:
                return step
        return None

    def step_map(self) -> dict[str, WorkflowStep]:
        """Return a mapping of step IDs to their corresponding definitions."""
        return {step.step_id: step for step in self.steps}

    def dependency_graph(self) -> dict[str, set[str]]:
        """Build a mapping from each step ID to the set of upstream step IDs."""
        graph: dict[str, set[str]] = {step.step_id: set(step.depends_on) for step in self.steps}
        for edge in self.edges:
            graph.setdefault(edge.target, set()).add(edge.source)
        return graph

    def to_dict(self) -> dict[str, Any]:
        """Serialize the full workflow definition into a JSON-compatible dictionary."""
        return {
            "workflow_id": self.workflow_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "steps": [step.to_dict() for step in self.steps],
            "edges": [edge.to_dict() for edge in self.edges],
            "variables": dict(self.variables),
            "metadata": dict(self.metadata),
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkflowDefinition:
        """Deserialize a workflow definition from a dictionary."""
        steps = [WorkflowStep.from_dict(item) for item in data.get("steps", [])]
        edges = [
            WorkflowEdge(
                source=str(edge["source"]),
                target=str(edge["target"]),
                condition=edge.get("condition"),
            )
            for edge in data.get("edges", [])
        ]
        return cls(
            workflow_id=str(data["workflow_id"]),
            name=str(data.get("name", data["workflow_id"])),
            version=str(data.get("version", "1.0.0")),
            description=str(data.get("description", "")),
            steps=steps,
            edges=edges,
            variables=dict(data.get("variables", {})),
            metadata=dict(data.get("metadata", {})),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass(slots=True)
class StepResult:
    """Outcome captured after attempting a single workflow step."""

    step_id: str
    status: StepStatus
    output: Any = None
    error: str | None = None
    duration_ms: float = 0.0
    attempts: int = 1
    started_at: datetime = field(default_factory=_utc_now)
    finished_at: datetime | None = None

    @property
    def ok(self) -> bool:
        """Return True when the step completed successfully or was skipped."""
        return self.status in {StepStatus.SUCCEEDED, StepStatus.SKIPPED}


@dataclass(slots=True)
class ExecutionContext:
    """Mutable state shared across steps within a single workflow run."""

    workflow_id: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    variables: dict[str, Any] = field(default_factory=dict)
    step_outputs: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    dry_run: bool = False
    started_at: datetime = field(default_factory=_utc_now)

    def set_output(self, step_id: str, value: Any) -> None:
        """Record the output payload produced by ``step_id``."""
        self.step_outputs[step_id] = value

    def get_value(self, key: str, default: Any = None) -> Any:
        """Resolve a variable from context variables, falling back to step outputs."""
        if key in self.variables:
            return self.variables[key]
        return self.step_outputs.get(key, default)


@dataclass(slots=True)
class WorkflowRunResult:
    """Aggregate report produced once a workflow run finishes."""

    workflow_id: str
    run_id: str
    status: WorkflowStatus
    step_results: dict[str, StepResult] = field(default_factory=dict)
    started_at: datetime = field(default_factory=_utc_now)
    finished_at: datetime | None = None
    error: str | None = None

    @property
    def duration_ms(self) -> float:
        """Return total wall-clock runtime in milliseconds."""
        end = self.finished_at or _utc_now()
        return max(0.0, (end - self.started_at).total_seconds() * 1000.0)


class StepExecutor(ABC):
    """Abstract interface implemented by runtime handlers executing workflow steps."""

    @abstractmethod
    def execute(self, step: WorkflowStep, context: ExecutionContext) -> Any:
        """Execute ``step`` using ``context`` and return its output payload."""
