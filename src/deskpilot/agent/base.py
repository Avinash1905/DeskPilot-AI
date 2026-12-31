"""Agent state machine and abstract execution loop base for DeskPilot-AI."""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable


class AgentState(str, Enum):
    """Explicit lifecycle states for a DeskPilot agent run."""

    IDLE = "idle"
    PLANNING = "planning"
    ACTING = "acting"
    OBSERVING = "observing"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


_TERMINAL_STATES = frozenset({AgentState.COMPLETED, AgentState.FAILED, AgentState.CANCELLED})

_ALLOWED_TRANSITIONS: dict[AgentState, frozenset[AgentState]] = {
    AgentState.IDLE: frozenset({AgentState.PLANNING, AgentState.CANCELLED}),
    AgentState.PLANNING: frozenset(
        {AgentState.ACTING, AgentState.WAITING_APPROVAL, AgentState.COMPLETED, AgentState.FAILED, AgentState.PAUSED, AgentState.CANCELLED}
    ),
    AgentState.ACTING: frozenset(
        {AgentState.OBSERVING, AgentState.FAILED, AgentState.PAUSED, AgentState.CANCELLED}
    ),
    AgentState.OBSERVING: frozenset(
        {AgentState.PLANNING, AgentState.COMPLETED, AgentState.FAILED, AgentState.PAUSED, AgentState.CANCELLED}
    ),
    AgentState.WAITING_APPROVAL: frozenset(
        {AgentState.ACTING, AgentState.PLANNING, AgentState.CANCELLED, AgentState.FAILED}
    ),
    AgentState.PAUSED: frozenset({AgentState.PLANNING, AgentState.ACTING, AgentState.CANCELLED}),
    AgentState.COMPLETED: frozenset({AgentState.IDLE}),
    AgentState.FAILED: frozenset({AgentState.IDLE}),
    AgentState.CANCELLED: frozenset({AgentState.IDLE}),
}


class TransitionError(RuntimeError):
    """Raised when an agent attempts an illegal state transition."""


@dataclass(frozen=True)
class AgentConfig:
    """Execution guardrails for an agent run."""

    name: str = "deskpilot-agent"
    max_steps: int = 12
    max_duration_seconds: float = 120.0
    stop_on_error: bool = False

    def __post_init__(self) -> None:
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1.")
        if self.max_duration_seconds <= 0:
            raise ValueError("max_duration_seconds must be > 0.")


@dataclass(frozen=True)
class AgentStep:
    """Immutable record of a single iteration inside the agent loop."""

    index: int
    state: AgentState
    thought: str = ""
    action: str | None = None
    observation: str = ""
    error: str | None = None
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


@dataclass
class AgentContext:
    """Mutable session context passed through a single agent task."""

    goal: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    metadata: dict[str, Any] = field(default_factory=dict)
    steps: list[AgentStep] = field(default_factory=list)
    final_answer: str = ""
    error: str | None = None


@dataclass(frozen=True)
class AgentResult:
    """Final outcome returned by BaseAgent.run."""

    run_id: str
    goal: str
    state: AgentState
    answer: str
    steps: tuple[AgentStep, ...]
    elapsed_seconds: float
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        """Return True if the run finished in COMPLETED state."""
        return self.state == AgentState.COMPLETED


StateListener = Callable[[AgentState, AgentState, AgentContext], None]


class BaseAgent(ABC):
    """Abstract base class implementing a guarded agent state machine loop."""

    def __init__(self, config: AgentConfig | None = None) -> None:
        self._config = config or AgentConfig()
        self._state = AgentState.IDLE
        self._cancelled = False
        self._listeners: list[StateListener] = []
        self._history: list[tuple[AgentState, AgentState]] = []

    @property
    def config(self) -> AgentConfig:
        """Return the agent configuration."""
        return self._config

    @property
    def state(self) -> AgentState:
        """Return the current lifecycle state."""
        return self._state

    @property
    def transition_history(self) -> list[tuple[AgentState, AgentState]]:
        """Return recorded state transitions."""
        return list(self._history)

    def add_listener(self, listener: StateListener) -> None:
        """Register a callback invoked on every state transition."""
        self._listeners.append(listener)

    def cancel(self) -> None:
        """Request cooperative cancellation of the active run."""
        self._cancelled = True

    def transition(self, target: AgentState, context: AgentContext | None = None) -> None:
        """Validate and apply a state transition."""
        allowed = _ALLOWED_TRANSITIONS.get(self._state, frozenset())
        if target not in allowed:
            raise TransitionError(f"Illegal transition: {self._state.value} -> {target.value}")
        previous = self._state
        self._state = target
        self._history.append((previous, target))
        if context is not None:
            for listener in self._listeners:
                listener(previous, target, context)

    def run(self, goal: str, *, metadata: dict[str, Any] | None = None) -> AgentResult:
        """Execute the agent loop until completion, cancellation, or limit."""
        if not goal.strip():
            raise ValueError("Agent goal must not be empty.")
        if self._state in _TERMINAL_STATES:
            self.transition(AgentState.IDLE)
        self._cancelled = False
        ctx = AgentContext(goal=goal.strip(), metadata=dict(metadata or {}))
        started = time.monotonic()

        self.transition(AgentState.PLANNING, ctx)
        try:
            for step_index in range(1, self._config.max_steps + 1):
                if self._cancelled:
                    ctx.error = "Cancelled by caller."
                    self.transition(AgentState.CANCELLED, ctx)
                    break
                if time.monotonic() - started > self._config.max_duration_seconds:
                    ctx.error = "Exceeded max_duration_seconds."
                    self.transition(AgentState.FAILED, ctx)
                    break
                step = self.execute_step(ctx, step_index)
                ctx.steps.append(step)
                if self._state == AgentState.COMPLETED:
                    break
                if step.error and self._config.stop_on_error:
                    ctx.error = step.error
                    self.transition(AgentState.FAILED, ctx)
                    break
                if self._state in _TERMINAL_STATES:
                    break
            else:
                ctx.error = f"Reached max_steps ({self._config.max_steps}) without completing."
                self.transition(AgentState.FAILED, ctx)
        except Exception as exc:
            ctx.error = str(exc)
            if self._state not in _TERMINAL_STATES:
                self.transition(AgentState.FAILED, ctx)

        elapsed = round(time.monotonic() - started, 4)
        return AgentResult(
            run_id=ctx.run_id,
            goal=ctx.goal,
            state=self._state,
            answer=ctx.final_answer,
            steps=tuple(ctx.steps),
            elapsed_seconds=elapsed,
            error=ctx.error,
        )

    @abstractmethod
    def execute_step(self, context: AgentContext, step_index: int) -> AgentStep:
        """Execute a single planning/action/observation iteration."""
