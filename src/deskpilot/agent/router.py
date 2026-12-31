"""Multi-agent task routing and handoff coordination for DeskPilot-AI."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


@dataclass(frozen=True)
class AgentSpec:
    """Declarative capability descriptor for a specialist agent."""

    agent_id: str
    description: str
    keywords: frozenset[str] = frozenset()
    tags: frozenset[str] = frozenset()
    priority: int = 50
    max_concurrent: int = 4
    enabled: bool = True


@dataclass(frozen=True)
class RouteDecision:
    """Outcome of scoring candidate agents for an incoming task."""

    target_agent: str
    score: float
    matched_terms: tuple[str, ...]
    used_fallback: bool
    reason: str


@dataclass(frozen=True)
class HandoffEnvelope:
    """Structured payload transferred during an agent-to-agent handoff."""

    handoff_id: str
    source_agent: str
    target_agent: str
    task: str
    context: dict[str, Any]
    reason: str
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


class TaskRouter:
    """Routes tasks to specialist agents using capability and load scoring."""

    def __init__(self, *, fallback_agent: str | None = None) -> None:
        self._agents: dict[str, AgentSpec] = {}
        self._active_load: dict[str, int] = {}
        self._fallback_agent = fallback_agent
        self._handoffs: list[HandoffEnvelope] = []

    def register(self, spec: AgentSpec, *, overwrite: bool = True) -> None:
        """Register a specialist agent definition."""
        if not spec.agent_id.strip():
            raise ValueError("agent_id must not be empty.")
        if not overwrite and spec.agent_id in self._agents:
            raise ValueError(f"Agent already registered: {spec.agent_id}")
        self._agents[spec.agent_id] = spec
        self._active_load.setdefault(spec.agent_id, 0)

    def set_load(self, agent_id: str, active_tasks: int) -> None:
        """Update the current active task count for load-aware routing."""
        if agent_id not in self._agents:
            raise KeyError(f"Unknown agent: {agent_id}")
        self._active_load[agent_id] = max(0, int(active_tasks))

    def list_agents(self) -> list[AgentSpec]:
        """Return registered agents sorted by ID."""
        return sorted(self._agents.values(), key=lambda a: a.agent_id)

    def route(
        self,
        task: str,
        *,
        tags: Sequence[str] = (),
        exclude: Sequence[str] = (),
    ) -> RouteDecision:
        """Select the best enabled agent for the given task description."""
        if not self._agents:
            raise RuntimeError("No agents registered in TaskRouter.")
        task_terms = _tokenize(task)
        tag_set = {t.strip().lower() for t in tags if t.strip()}
        excluded = set(exclude)

        ranked: list[tuple[float, int, str, tuple[str, ...]]] = []
        for agent_id, spec in self._agents.items():
            if not spec.enabled or agent_id in excluded:
                continue
            load = self._active_load.get(agent_id, 0)
            if load >= spec.max_concurrent:
                continue
            kw_matches = task_terms & {k.lower() for k in spec.keywords}
            desc_matches = task_terms & _tokenize(spec.description)
            tag_matches = tag_set & {t.lower() for t in spec.tags}
            score = len(kw_matches) * 3.0 + len(tag_matches) * 4.0 + len(desc_matches) * 1.0
            if score > 0:
                score += spec.priority / 100.0 - (load * 0.25)
                matched = tuple(sorted(kw_matches | tag_matches | desc_matches))
                ranked.append((score, spec.priority, agent_id, matched))

        if ranked:
            ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
            best_score, _, target, matched = ranked[0]
            return RouteDecision(
                target_agent=target,
                score=round(best_score, 3),
                matched_terms=matched,
                used_fallback=False,
                reason=f"Matched terms: {', '.join(matched)}",
            )

        if self._fallback_agent and self._fallback_agent in self._agents and self._fallback_agent not in excluded:
            return RouteDecision(
                target_agent=self._fallback_agent,
                score=0.0,
                matched_terms=(),
                used_fallback=True,
                reason="No specialist matched; routed to fallback agent.",
            )
        raise LookupError(f"No suitable agent available for task: {task!r}")

    def handoff(
        self,
        source_agent: str,
        task: str,
        *,
        context: Mapping[str, Any] | None = None,
        tags: Sequence[str] = (),
        target_agent: str | None = None,
        reason: str = "",
    ) -> HandoffEnvelope:
        """Create and record a handoff envelope to the target or routed agent."""
        if target_agent is not None:
            if target_agent not in self._agents:
                raise KeyError(f"Unknown target agent: {target_agent}")
            chosen = target_agent
            chosen_reason = reason or "Explicit handoff target."
        else:
            decision = self.route(task, tags=tags, exclude=(source_agent,))
            chosen = decision.target_agent
            chosen_reason = reason or decision.reason

        envelope = HandoffEnvelope(
            handoff_id=uuid.uuid4().hex[:10],
            source_agent=source_agent,
            target_agent=chosen,
            task=task,
            context=dict(context or {}),
            reason=chosen_reason,
        )
        self._handoffs.append(envelope)
        self._active_load[chosen] = self._active_load.get(chosen, 0) + 1
        return envelope

    def complete_handoff(self, handoff_id: str) -> bool:
        """Decrement target agent load for a recorded handoff ID."""
        for env in self._handoffs:
            if env.handoff_id == handoff_id:
                current = self._active_load.get(env.target_agent, 0)
                self._active_load[env.target_agent] = max(0, current - 1)
                return True
        return False

    def handoff_history(self, limit: int = 50) -> list[HandoffEnvelope]:
        """Return recent handoff envelopes."""
        return self._handoffs[-max(1, limit):]
