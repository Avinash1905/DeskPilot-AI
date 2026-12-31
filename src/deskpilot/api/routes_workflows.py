"""Workflow DAG and cron schedule routes."""

from __future__ import annotations

import time
from collections import deque
from typing import Any

from deskpilot.api.schemas import (
    ScheduleCreateRequest,
    ScheduleResponse,
    WorkflowCreateRequest,
    WorkflowResponse,
    to_dict,
)

try:
    from fastapi import APIRouter, HTTPException, Request

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover - optional dependency
    APIRouter = None  # type: ignore[assignment,misc]
    HTTPException = Exception  # type: ignore[assignment,misc]
    Request = Any  # type: ignore[assignment,misc]
    HAS_FASTAPI = False


def validate_dag(steps: list[dict[str, Any]]) -> list[str]:
    """Validate workflow step dependencies and return topological execution order."""
    if not steps:
        raise ValueError("Workflow must define at least one step")

    ids = [step["id"] for step in steps]
    if len(ids) != len(set(ids)):
        raise ValueError("Workflow step IDs must be unique")

    step_set = set(ids)
    indegree: dict[str, int] = {step_id: 0 for step_id in ids}
    adjacency: dict[str, list[str]] = {step_id: [] for step_id in ids}

    for step in steps:
        for dep in step.get("depends_on", []):
            if dep not in step_set:
                raise ValueError(f"Step {step['id']!r} depends on unknown step {dep!r}")
            adjacency[dep].append(step["id"])
            indegree[step["id"]] += 1

    queue = deque([step_id for step_id in ids if indegree[step_id] == 0])
    order: list[str] = []
    while queue:
        current = queue.popleft()
        order.append(current)
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(ids):
        raise ValueError("Workflow DAG contains a dependency cycle")
    return order


def validate_cron(expression: str) -> str:
    """Perform basic 5-field cron syntax validation."""
    expr = expression.strip()
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("Cron expression must have exactly 5 whitespace-separated fields")
    return expr


def create_workflow_logic(state: Any, payload: WorkflowCreateRequest) -> dict[str, Any]:
    data = to_dict(payload)
    steps = [to_dict(step) for step in data.get("steps", [])]
    order = validate_dag(steps)
    workflow_id = state.next_id("wf")
    record = {
        "id": workflow_id,
        "name": data["name"].strip(),
        "description": data.get("description", ""),
        "steps": steps,
        "execution_order": order,
        "created_at": time.time(),
    }
    state.workflows[workflow_id] = record
    state.record_audit(
        action="workflow.create",
        target=workflow_id,
        outcome="allowed",
        details={"name": record["name"], "steps": len(steps)},
    )
    return record


def create_schedule_logic(state: Any, payload: ScheduleCreateRequest) -> dict[str, Any]:
    data = to_dict(payload)
    wf_id = data["workflow_id"]
    if wf_id not in state.workflows:
        raise KeyError(f"Workflow {wf_id!r} not found")
    cron = validate_cron(data["cron"])
    sched_id = state.next_id("sch")
    record = {
        "id": sched_id,
        "workflow_id": wf_id,
        "cron": cron,
        "enabled": bool(data.get("enabled", True)),
        "label": data.get("label", ""),
        "last_run_at": None,
        "created_at": time.time(),
    }
    state.schedules[sched_id] = record
    state.record_audit(
        action="schedule.create",
        target=sched_id,
        outcome="allowed",
        details={"workflow_id": wf_id, "cron": cron},
    )
    return record


def trigger_workflow_run_logic(state: Any, workflow_id: str) -> dict[str, Any]:
    wf = state.workflows.get(workflow_id)
    if wf is None:
        raise KeyError(f"Workflow {workflow_id!r} not found")
    run_id = state.next_id("run")
    now = time.time()
    run = {
        "id": run_id,
        "workflow_id": workflow_id,
        "status": "completed",
        "executed_steps": list(wf["execution_order"]),
        "started_at": now,
        "finished_at": now,
    }
    state.workflow_runs[run_id] = run
    state.record_audit(
        action="workflow.run",
        target=workflow_id,
        outcome="allowed",
        details={"run_id": run_id},
    )
    return run


if HAS_FASTAPI:
    router = APIRouter(tags=["workflows"])

    @router.post("/workflows", response_model=WorkflowResponse, status_code=201)
    def create_workflow(payload: WorkflowCreateRequest, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        try:
            return create_workflow_logic(state, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/workflows", response_model=list[WorkflowResponse])
    def list_workflows(request: Request) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        items = list(state.workflows.values())
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items

    @router.get("/workflows/{workflow_id}", response_model=WorkflowResponse)
    def get_workflow(workflow_id: str, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        wf = state.workflows.get(workflow_id)
        if wf is None:
            raise HTTPException(status_code=404, detail=f"Workflow {workflow_id!r} not found")
        return wf

    @router.post("/workflows/{workflow_id}/run", status_code=201)
    def run_workflow(workflow_id: str, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        try:
            return trigger_workflow_run_logic(state, workflow_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/workflows/{workflow_id}", status_code=204)
    def delete_workflow(workflow_id: str, request: Request) -> None:
        state = request.app.state.deskpilot
        if workflow_id not in state.workflows:
            raise HTTPException(status_code=404, detail=f"Workflow {workflow_id!r} not found")
        del state.workflows[workflow_id]
        state.record_audit(action="workflow.delete", target=workflow_id, outcome="allowed")

    @router.post("/schedules", response_model=ScheduleResponse, status_code=201)
    def create_schedule(payload: ScheduleCreateRequest, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        try:
            return create_schedule_logic(state, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/schedules", response_model=list[ScheduleResponse])
    def list_schedules(request: Request) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        items = list(state.schedules.values())
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items

    @router.delete("/schedules/{schedule_id}", status_code=204)
    def delete_schedule(schedule_id: str, request: Request) -> None:
        state = request.app.state.deskpilot
        if schedule_id not in state.schedules:
            raise HTTPException(status_code=404, detail=f"Schedule {schedule_id!r} not found")
        del state.schedules[schedule_id]
        state.record_audit(action="schedule.delete", target=schedule_id, outcome="allowed")

else:  # pragma: no cover - optional dependency
    router = None
