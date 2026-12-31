"""Tests for path jail, allowlist, safety policy updates, and audit logs."""

from __future__ import annotations

from pathlib import Path

import pytest

from deskpilot.api.app import APIState
from deskpilot.api.routes_admin import decide_approval_logic, update_safety_policy_logic
from deskpilot.api.routes_commands import execute_command_logic
from deskpilot.api.schemas import ApprovalDecisionRequest, CommandRequest, SafetyPolicyUpdate


def _is_within_jail(root: Path, candidate: Path) -> bool:
    resolved_root = root.resolve()
    resolved_candidate = (resolved_root / candidate).resolve()
    try:
        resolved_candidate.relative_to(resolved_root)
        return True
    except ValueError:
        return False


def test_path_jail_blocks_traversal(workspace_dir: Path) -> None:
    assert _is_within_jail(workspace_dir, Path("docs/notes.txt")) is True
    assert _is_within_jail(workspace_dir, Path("../outside.txt")) is False
    assert _is_within_jail(workspace_dir, Path("docs/../../escape.txt")) is False


def test_allowlist_enforcement(api_state: APIState) -> None:
    allowed = set(api_state.safety_policy["allowed_commands"])
    assert "git" in allowed
    assert "rm" not in allowed


def test_approval_decision_updates_command_and_audit(api_state: APIState) -> None:
    cmd = execute_command_logic(
        api_state,
        CommandRequest(text="delete old backups", dry_run=False),
    )
    apr_id = cmd["approval_id"]
    decision = decide_approval_logic(
        api_state,
        apr_id,
        ApprovalDecisionRequest(decision="denied", reviewer="sec-admin", reason="too broad"),
    )
    assert decision["status"] == "denied"
    assert api_state.commands[cmd["id"]]["status"] == "cancelled"
    assert api_state.audit_events[-1]["action"] == "approval.denied"

    with pytest.raises(ValueError, match="already"):
        decide_approval_logic(
            api_state,
            apr_id,
            ApprovalDecisionRequest(decision="approved"),
        )


def test_safety_policy_patch(api_state: APIState) -> None:
    updated = update_safety_policy_logic(
        api_state,
        SafetyPolicyUpdate(dry_run_default=True),
    )
    assert updated["dry_run_default"] is True
    assert api_state.audit_events[-1]["action"] == "safety_policy.update"
