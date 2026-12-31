"""Core configuration, ID generation, and state snapshot tests."""

from __future__ import annotations

from deskpilot.api.app import APIState, AppConfig


def test_app_config_defaults() -> None:
    cfg = AppConfig()
    assert cfg.api_prefix == "/api/v1"
    assert cfg.rate_limit_capacity > 0
    assert cfg.rate_limit_refill > 0


def test_api_state_ids_are_unique_and_prefixed(api_state: APIState) -> None:
    ids = {api_state.next_id("cmd") for _ in range(50)}
    assert len(ids) == 50
    assert all(item.startswith("cmd_") for item in ids)


def test_api_state_audit_cap_and_snapshot(api_state: APIState) -> None:
    api_state.record_audit(action="core.boot", actor="test", outcome="allowed")
    api_state.approvals["apr_1"] = {"id": "apr_1", "status": "pending"}
    api_state.approvals["apr_2"] = {"id": "apr_2", "status": "approved"}

    stats = api_state.snapshot_stats()
    assert stats["audit_events_count"] == 1
    assert stats["pending_approvals"] == 1
    assert stats["uptime_seconds"] >= 0.0
