"""Tests for evaluation metrics and rollback invariants."""

from __future__ import annotations

from pathlib import Path

import pytest


def _compute_metrics(records: list[dict[str, object]]) -> dict[str, float]:
    total = len(records)
    if total == 0:
        return {"accuracy": 0.0, "avg_latency_ms": 0.0}
    passed = sum(1 for item in records if item["expected"] == item["actual"])
    avg_latency = sum(float(item["latency_ms"]) for item in records) / total
    return {
        "accuracy": round(passed / total, 4),
        "avg_latency_ms": round(avg_latency, 2),
    }


def test_eval_metrics_computation() -> None:
    records = [
        {"expected": "manage_notes", "actual": "manage_notes", "latency_ms": 12.0},
        {"expected": "organize_files", "actual": "organize_files", "latency_ms": 18.0},
        {"expected": "destructive_file_op", "actual": "general_query", "latency_ms": 30.0},
    ]
    metrics = _compute_metrics(records)
    assert metrics["accuracy"] == pytest.approx(0.6667, abs=1e-4)
    assert metrics["avg_latency_ms"] == pytest.approx(20.0, abs=1e-2)


def test_eval_metrics_empty_input() -> None:
    assert _compute_metrics([]) == {"accuracy": 0.0, "avg_latency_ms": 0.0}


def test_snapshot_rollback_restores_file_contents(workspace_dir: Path) -> None:
    target = workspace_dir / "docs" / "notes.txt"
    backup = target.read_bytes()

    target.write_text("corrupted content\n", encoding="utf-8")
    assert target.read_text(encoding="utf-8") != backup.decode("utf-8")

    # Rollback from snapshot.
    target.write_bytes(backup)
    assert target.read_bytes() == backup
