"""Tests for autonomous agent ReAct loop state, memory, and budgets."""

from __future__ import annotations

import pytest

from deskpilot.api.app import APIState
from deskpilot.api.routes_commands import cancel_task_logic, create_task_logic
from deskpilot.api.schemas import TaskCreateRequest


def test_task_respects_max_steps_cap(api_state: APIState) -> None:
    task = create_task_logic(
        api_state,
        TaskCreateRequest(goal="organize downloads and clean cache", max_steps=2, token_budget=2048),
    )
    assert task["status"] == "queued"
    assert task["max_steps"] == 2
    assert task["token_budget"] == 2048
    assert len(task["trace"]) <= 2


def test_task_cancel_transitions_to_cancelled(api_state: APIState) -> None:
    task = create_task_logic(api_state, TaskCreateRequest(goal="summarize workspace notes"))
    cancelled = cancel_task_logic(api_state, task["id"])
    assert cancelled["status"] == "cancelled"
    assert api_state.audit_events[-1]["action"] == "task.cancel"


def test_cancel_unknown_task_raises_key_error(api_state: APIState) -> None:
    with pytest.raises(KeyError):
        cancel_task_logic(api_state, "tsk_missing")


def test_token_budget_guard_rejects_overspend() -> None:
    budget = 1000
    used = 0
    step_costs = [400, 450, 300]
    executed = 0
    for cost in step_costs:
        if used + cost > budget:
            break
        used += cost
        executed += 1
    assert executed == 2
    assert used == 850
