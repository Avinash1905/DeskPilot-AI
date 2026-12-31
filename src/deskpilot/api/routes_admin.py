"""Approvals, safety policy, audit log, and notes routes."""

from __future__ import annotations

import time
from typing import Any

from deskpilot.api.schemas import (
    ApprovalDecisionRequest,
    ApprovalResponse,
    AuditEventResponse,
    NoteCreateRequest,
    NoteResponse,
    SafetyPolicyResponse,
    SafetyPolicyUpdate,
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


def decide_approval_logic(
    state: Any,
    approval_id: str,
    payload: ApprovalDecisionRequest,
) -> dict[str, Any]:
    """Record an approval decision and propagate status to any linked command."""
    approval = state.approvals.get(approval_id)
    if approval is None:
        raise KeyError(f"Approval {approval_id!r} not found")
    if approval["status"] != "pending":
        raise ValueError(f"Approval {approval_id!r} is already {approval['status']!r}")

    data = to_dict(payload)
    decision = data["decision"]
    approval["status"] = decision
    approval["reviewer"] = data.get("reviewer", "local-admin")
    approval["reason"] = data.get("reason", approval.get("reason", ""))
    approval["decided_at"] = time.time()

    cmd_id = approval.get("command_id")
    if cmd_id and cmd_id in state.commands:
        cmd = state.commands[cmd_id]
        if decision == "approved":
            cmd["status"] = "completed"
            cmd["output"] = f"Approved by {approval['reviewer']} and executed."
        else:
            cmd["status"] = "cancelled"
            cmd["output"] = f"Denied by {approval['reviewer']}."

    state.record_audit(
        action=f"approval.{decision}",
        actor=approval["reviewer"],
        target=approval_id,
        risk_level=approval.get("risk_level", "high"),
        outcome=decision,
        details={"command_id": cmd_id},
    )
    return approval


def update_safety_policy_logic(state: Any, payload: SafetyPolicyUpdate) -> dict[str, Any]:
    """Patch runtime safety policy fields in-place."""
    updates = {k: v for k, v in to_dict(payload).items() if v is not None}
    state.safety_policy.update(updates)
    state.record_audit(
        action="safety_policy.update",
        target="policy",
        risk_level="medium",
        outcome="allowed",
        details={"updated_fields": sorted(updates.keys())},
    )
    return dict(state.safety_policy)


def create_note_logic(state: Any, payload: NoteCreateRequest) -> dict[str, Any]:
    data = to_dict(payload)
    now = time.time()
    note_id = state.next_id("note")
    note = {
        "id": note_id,
        "title": data["title"].strip(),
        "content": data.get("content", ""),
        "tags": list(data.get("tags", [])),
        "created_at": now,
        "updated_at": now,
    }
    state.notes[note_id] = note
    state.record_audit(action="note.create", target=note_id, outcome="allowed")
    return note


if HAS_FASTAPI:
    router = APIRouter(tags=["admin"])

    @router.get("/approvals", response_model=list[ApprovalResponse])
    def list_approvals(request: Request, status: str | None = None) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        items = list(state.approvals.values())
        if status:
            items = [item for item in items if item["status"] == status]
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items

    @router.post("/approvals/{approval_id}/decide", response_model=ApprovalResponse)
    def decide_approval(
        approval_id: str,
        payload: ApprovalDecisionRequest,
        request: Request,
    ) -> dict[str, Any]:
        state = request.app.state.deskpilot
        try:
            return decide_approval_logic(state, approval_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/safety/policy", response_model=SafetyPolicyResponse)
    def get_safety_policy(request: Request) -> dict[str, Any]:
        return dict(request.app.state.deskpilot.safety_policy)

    @router.patch("/safety/policy", response_model=SafetyPolicyResponse)
    def patch_safety_policy(payload: SafetyPolicyUpdate, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        return update_safety_policy_logic(state, payload)

    @router.get("/audit", response_model=list[AuditEventResponse])
    def list_audit_events(
        request: Request,
        limit: int = 100,
        outcome: str | None = None,
        risk_level: str | None = None,
    ) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        events = list(reversed(state.audit_events))
        if outcome:
            events = [ev for ev in events if ev.get("outcome") == outcome]
        if risk_level:
            events = [ev for ev in events if ev.get("risk_level") == risk_level]
        return events[: max(1, min(limit, 500))]

    @router.get("/notes", response_model=list[NoteResponse])
    def list_notes(request: Request) -> list[dict[str, Any]]:
        state = request.app.state.deskpilot
        notes = list(state.notes.values())
        notes.sort(key=lambda item: item["updated_at"], reverse=True)
        return notes

    @router.post("/notes", response_model=NoteResponse, status_code=201)
    def create_note(payload: NoteCreateRequest, request: Request) -> dict[str, Any]:
        state = request.app.state.deskpilot
        return create_note_logic(state, payload)

    @router.delete("/notes/{note_id}", status_code=204)
    def delete_note(note_id: str, request: Request) -> None:
        state = request.app.state.deskpilot
        if note_id not in state.notes:
            raise HTTPException(status_code=404, detail=f"Note {note_id!r} not found")
        del state.notes[note_id]
        state.record_audit(action="note.delete", target=note_id, outcome="allowed")

else:  # pragma: no cover - optional dependency
    router = None
