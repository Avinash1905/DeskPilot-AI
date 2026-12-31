"""Tests for command intent classification, planning, and macro safety."""

from __future__ import annotations

import pytest

from deskpilot.api.app import APIState
from deskpilot.api.routes_commands import classify_command_intent, execute_command_logic
from deskpilot.api.schemas import CommandRequest


@pytest.mark.parametrize(
    ("text", "expected_intent", "expected_risk"),
    [
        ("delete old logs from tmp", "destructive_file_op", "high"),
        ("organize downloads folder", "organize_files", "medium"),
        ("create a quick note about launch", "manage_notes", "low"),
        ("trigger workflow backup", "workflow_control", "low"),
        ("what time is it?", "general_query", "low"),
    ],
)
def test_classify_command_intent(text: str, expected_intent: str, expected_risk: str) -> None:
    intent, plan, risk = classify_command_intent(text)
    assert intent == expected_intent
    assert risk == expected_risk
    assert len(plan) >= 2


def test_dry_run_skips_approval_gate(api_state: APIState) -> None:
    result = execute_command_logic(
        api_state,
        CommandRequest(text="delete temporary cache", dry_run=True),
    )
    assert result["status"] == "completed"
    assert result["requires_approval"] is False
    assert api_state.approvals == {}


def test_high_risk_command_creates_pending_approval(api_state: APIState) -> None:
    result = execute_command_logic(
        api_state,
        CommandRequest(text="delete stale build artifacts", dry_run=False),
    )
    assert result["status"] == "waiting_approval"
    assert result["requires_approval"] is True
    approval_id = result["approval_id"]
    assert approval_id in api_state.approvals
    assert api_state.approvals[approval_id]["status"] == "pending"


def test_blocked_pattern_raises_and_audits(api_state: APIState) -> None:
    with pytest.raises(ValueError, match="blocked by safety policy"):
        execute_command_logic(api_state, CommandRequest(text="run sudo rm -rf / now"))
    assert api_state.audit_events[-1]["outcome"] == "blocked"
