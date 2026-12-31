"""Command execution and autonomous agent task routes."""

from __future__ import annotations

import time
from typing import Any

from deskpilot.api.schemas import (
    CommandRequest,
    CommandResponse,
    TaskCreateRequest,
    TaskResponse,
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


def classify_command_intent(text: str) -> tuple[str, list[str], str]:
    """Classify a command string into ``(intent, plan_steps, risk_level)``."""
    lowered = text.lower().strip()
    if any(token in lowered for token in ("delete", "remove", "rm ", "wipe", "purge")):
        return (
            "destructive_file_op",
            ["Parse target paths", "Verify path jail", "Request human approval", "Execute deletion"],
            "high",
        )
    if any(token in lowered for token in ("organize", "sort", "clean", "downloads")):
        return (
            "organize_files",
            ["Scan target directory", "Group files by category", "Preview moves", "Apply moves"],
            "medium",
        )
    if any(token in lowered for token in ("note", "remind", "memo", "todo")):
        return (
            "manage_notes",
            ["Extract note title and body", "Store note in workspace"],
            "low",
        )
    if any(token in lowered for token in ("workflow", "schedule", "cron")):
        return (
            "workflow_control",
            ["Resolve workflow definition", "Validate DAG", "Queue run"],
            "low",
        )
    return (
        "general_query",
        ["Parse user intent", "Query desktop context", "Format response"],
        "low",
    )


def execute_command_logic(state: Any, payload: CommandRequest) -> dict[str, Any]:
    """Execute or queue a command against ``state`` (framework-agnostic)."""
    data = to_dict(payload)
    text = data["text"].strip()
    actor = data.get("actor", "local-user")
    dry_run = bool(data.get("dry_run", False)) or bool(state.safety_policy.get("dry_run_default", False))

    intent, plan, risk_level = classify_command_intent(text)
    blocked_patterns = state.safety_policy.get("blocked_patterns", [])
    lowered = text.lower()
    for pattern in blocked_patterns:
        if pattern.lower() in lowered:
            state.record_audit(
                action="command.blocked",
                actor=actor,
                target=text[:120],
                risk_level="critical",
                outcome="blocked",
                details={"matched_pattern": pattern},
            )
            raise ValueError(f"Command blocked by safety policy (pattern: {pattern!r})")

    cmd_id = state.next_id("cmd")
    approval_risks = set(state.safety_policy.get("require_approval_for_risk", ["high", "critical"]))
    needs_approval = (not dry_run) and (risk_level in approval_risks)

    approval_id: str | None = None
    status = "completed"
    output = f"[dry-run] Planned {len(plan)} steps for intent '{intent}'." if dry_run else f"Completed intent '{intent}' ({len(plan)} steps)."

    if needs_approval:
        approval_id = state.next_id("apr")
        status = "waiting_approval"
        output = f"Queued for approval ({approval_id}) due to '{risk_level}' risk."
        state.approvals[approval_id] = {
            "id": approval_id,
            "action": text,
            "risk_level": risk_level,
            "status": "pending",
            "requested_by": actor,
            "command_id": cmd_id,
            "reviewer": None,
            "reason": f"Automatic gate for intent '{intent}'",
            "created_at": time.time(),
            "decided_at": None,
        }

    record = {
        "id": cmd_id,
        "text": text,
        "intent": intent,
        "plan": plan,
        "risk_level": risk_level,
        "status": status,
        "requires_approval": needs_approval,
        "approval_id": approval_id,
        "output": output,
        "created_at": time.time(),
    }
    state.commands[cmd_id] = record
    state.record_audit(
        action="command.execute",
        actor=actor,
        target=cmd_id,
        risk_level=risk_level,
        outcome="queued_approval" if needs_approval else ("dry_run" if dry_run else "allowed"),
        details={"intent": intent, "dry_run": dry_run},
    )
    return record


def create_task_logic(state: Any, payload: TaskCreateRequest) -> dict[str, Any]:
    """Create and seed an agent task entry inside ``state``."""
    data = to_dict(payload)
    now = time.time()
    task_id = state.next_id("tsk")
    intent, plan, risk_level = classify_command_intent(data["goal"])
    trace = [
        {"step": idx + 1, "thought": step, "status": "planned", "timestamp": now}
        for idx, step in enumerate(plan[: data.get("max_steps", 8)])
    ]
    task = {
        "id": task_id,
        "goal": data["goal"].strip(),
        "status": "queued",
        "steps_completed": 0,
        "max_steps": data.get("max_steps", 8),
        "token_budget": data.get("token_budget", 8000),
        "tokens_used": 0,
        "trace": trace,
        "result": None,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    state.tasks[task_id] = task
    state.record_audit(
        action="task.create",
        actor=data.get("actor", "local-user"),
        target=task_id,
        risk_level=risk_level,
        outcome="allowed",
        details={"intent": intent, "max_steps": task["max_steps"]},
    )
    return task


def cancel_task_logic(state: Any, task_id: str) -> dict[str, Any]:
    """Cancel an existing task if not already terminal."""
    task = state.tasks.get(task_id)
    if task is None:
        raise KeyError(f"Task {task_id!r} not found")
    if task["status"] not in {"completed", "failed", "cancelled"}:
        task["status"] = "cancelled"
        task["updated_at"] = time.time()
        state.record_audit(action="task.cancel", target=task_id, outcome="cancelled")
    return task


if HAS_FASTAPI:
    router = APIRouter(tags=["commands"])

    @router.post("/commands", response_model=CommandResponse, status_code=201)
    def run_command(payload: CommandRequest, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        try:
            return execute_command_logic(state, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/commands", response_model=list[CommandResponse])
    def list_commands(request: Request, limit: int = 50) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        items = list(state.commands.values())
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items[: max(1, min(limit, 200))]

    @router.get("/commands/{command_id}", response_model=CommandResponse)
    def get_command(command_id: str, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        cmd = state.commands.get(command_id)
        if cmd is None:
            raise HTTPException(status_code=404, detail=f"Command {command_id!r} not found")
        return cmd

    @router.post("/tasks", response_model=TaskResponse, status_code=201)
    def create_task(payload: TaskCreateRequest, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        return create_task_logic(state, payload)

    @router.get("/tasks", response_model=list[TaskResponse])
    def list_tasks(request: Request, status: str | None = None) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        tasks = list(state.tasks.values())
        if status:
            tasks = [t for t in tasks if t["status"] == status]
        tasks.sort(key=lambda item: item["created_at"], reverse=True)
        return tasks

    @router.get("/tasks/{task_id}", response_model=TaskResponse)
    def get_task(task_id: str, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        task = state.tasks.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail=f"Task {task_id!r} not found")
        return task

    @router.post("/tasks/{task_id}/cancel", response_model=TaskResponse)
    def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        try:
            return cancel_task_logic(state, task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

else:  # pragma: no cover - optional dependency
    router = None
