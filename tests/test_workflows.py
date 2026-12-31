"""Tests for DAG validation, cron syntax, and workflow scheduling."""

from __future__ import annotations

import pytest

from deskpilot.api.app import APIState
from deskpilot.api.routes_workflows import (
    create_schedule_logic,
    create_workflow_logic,
    trigger_workflow_run_logic,
    validate_cron,
    validate_dag,
)
from deskpilot.api.schemas import ScheduleCreateRequest, WorkflowCreateRequest, WorkflowStepSchema


def test_validate_dag_topological_order() -> None:
    steps = [
        {"id": "report", "action": "emit", "depends_on": ["lint", "test"]},
        {"id": "lint", "action": "lint", "depends_on": ["fetch"]},
        {"id": "test", "action": "test", "depends_on": ["fetch"]},
        {"id": "fetch", "action": "fetch", "depends_on": []},
    ]
    order = validate_dag(steps)
    assert order[0] == "fetch"
    assert order[-1] == "report"
    assert set(order[1:3]) == {"lint", "test"}


def test_validate_dag_rejects_cycles() -> None:
    steps = [
        {"id": "a", "action": "run_a", "depends_on": ["b"]},
        {"id": "b", "action": "run_b", "depends_on": ["a"]},
    ]
    with pytest.raises(ValueError, match="cycle"):
        validate_dag(steps)


def test_validate_dag_rejects_unknown_dependency() -> None:
    steps = [{"id": "a", "action": "run_a", "depends_on": ["ghost"]}]
    with pytest.raises(ValueError, match="unknown step"):
        validate_dag(steps)


def test_validate_cron_fields() -> None:
    assert validate_cron("0 9 * * 1-5") == "0 9 * * 1-5"
    with pytest.raises(ValueError, match="5 whitespace-separated"):
        validate_cron("0 9 * *")


def test_workflow_create_schedule_and_run(api_state: APIState) -> None:
    wf = create_workflow_logic(
        api_state,
        WorkflowCreateRequest(
            name="Morning Brief",
            description="Collect notes and summarize",
            steps=[
                WorkflowStepSchema(id="s1", action="read_notes"),
                WorkflowStepSchema(id="s2", action="summarize", depends_on=["s1"]),
            ],
        ),
    )
    assert wf["execution_order"] == ["s1", "s2"]

    sch = create_schedule_logic(
        api_state,
        ScheduleCreateRequest(workflow_id=wf["id"], cron="0 8 * * *", label="daily"),
    )
    assert sch["enabled"] is True

    run = trigger_workflow_run_logic(api_state, wf["id"])
    assert run["status"] == "completed"
    assert run["executed_steps"] == ["s1", "s2"]
