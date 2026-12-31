"""Workflow run history storage and execution metrics aggregation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import math
from pathlib import Path
from typing import Any

from deskpilot.workflows.base import StepStatus, WorkflowRunResult, WorkflowStatus


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[index]


@dataclass(frozen=True, slots=True)
class StepMetric:
    """Aggregated runtime telemetry for a single step ID across runs."""

    step_id: str
    executions: int
    succeeded: int
    failed: int
    skipped: int
    avg_duration_ms: float
    p95_duration_ms: float


@dataclass(frozen=True, slots=True)
class RunRecord:
    """Compact serializable summary of a completed workflow execution."""

    run_id: str
    workflow_id: str
    status: WorkflowStatus
    started_at: str
    finished_at: str | None
    duration_ms: float
    step_statuses: dict[str, str] = field(default_factory=dict)
    step_durations_ms: dict[str, float] = field(default_factory=dict)
    error: str | None = None

    @classmethod
    def from_run_result(cls, result: WorkflowRunResult) -> RunRecord:
        """Convert a ``WorkflowRunResult`` into a compact ``RunRecord``."""
        return cls(
            run_id=result.run_id,
            workflow_id=result.workflow_id,
            status=result.status,
            started_at=result.started_at.isoformat(),
            finished_at=result.finished_at.isoformat() if result.finished_at else None,
            duration_ms=result.duration_ms,
            step_statuses={sid: res.status.value for sid, res in result.step_results.items()},
            step_durations_ms={sid: res.duration_ms for sid, res in result.step_results.items()},
            error=result.error,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the run record into a JSON-compatible dictionary."""
        return {
            "run_id": self.run_id,
            "workflow_id": self.workflow_id,
            "status": self.status.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "step_statuses": dict(self.step_statuses),
            "step_durations_ms": dict(self.step_durations_ms),
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunRecord:
        """Deserialize a ``RunRecord`` from a JSON dictionary."""
        return cls(
            run_id=str(data["run_id"]),
            workflow_id=str(data["workflow_id"]),
            status=WorkflowStatus(data["status"]),
            started_at=str(data["started_at"]),
            finished_at=data.get("finished_at"),
            duration_ms=float(data.get("duration_ms", 0.0)),
            step_statuses=dict(data.get("step_statuses", {})),
            step_durations_ms={
                k: float(v) for k, v in data.get("step_durations_ms", {}).items()
            },
            error=data.get("error"),
        )


@dataclass(frozen=True, slots=True)
class WorkflowMetrics:
    """Aggregate health and latency metrics for a workflow or entire store."""

    workflow_id: str | None
    total_runs: int
    succeeded_runs: int
    failed_runs: int
    partial_runs: int
    success_rate: float
    avg_duration_ms: float
    p95_duration_ms: float
    step_metrics: dict[str, StepMetric]


class RunHistoryStore:
    """Tracks workflow execution records in memory with optional JSONL persistence."""

    def __init__(self, path: Path | None = None, *, max_records: int = 1000) -> None:
        self._path = Path(path) if path is not None else None
        self._max_records = max_records
        self._records: list[RunRecord] = []
        if self._path is not None and self._path.exists():
            self._load()

    def record(self, result: WorkflowRunResult) -> RunRecord:
        """Persist a completed ``WorkflowRunResult`` and return the created record."""
        entry = RunRecord.from_run_result(result)
        self._records.append(entry)
        if len(self._records) > self._max_records:
            self._records = self._records[-self._max_records :]
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry.to_dict(), sort_keys=True) + "\n")
        return entry

    def query(
        self,
        *,
        workflow_id: str | None = None,
        status: WorkflowStatus | None = None,
        since: datetime | None = None,
        limit: int = 50,
    ) -> list[RunRecord]:
        """Return matching run records ordered newest-first."""
        matches: list[RunRecord] = []
        for rec in reversed(self._records):
            if workflow_id is not None and rec.workflow_id != workflow_id:
                continue
            if status is not None and rec.status != status:
                continue
            if since is not None and datetime.fromisoformat(rec.started_at) < since:
                continue
            matches.append(rec)
            if len(matches) >= limit:
                break
        return matches

    def metrics(self, *, workflow_id: str | None = None) -> WorkflowMetrics:
        """Compute aggregate run and per-step metrics."""
        selected = [
            r for r in self._records if workflow_id is None or r.workflow_id == workflow_id
        ]
        total = len(selected)
        succeeded = sum(1 for r in selected if r.status == WorkflowStatus.SUCCEEDED)
        failed = sum(1 for r in selected if r.status == WorkflowStatus.FAILED)
        partial = sum(1 for r in selected if r.status == WorkflowStatus.PARTIAL)
        durations = [r.duration_ms for r in selected]

        per_step_status: dict[str, list[str]] = {}
        per_step_dur: dict[str, list[float]] = {}
        for rec in selected:
            for sid, st in rec.step_statuses.items():
                per_step_status.setdefault(sid, []).append(st)
            for sid, dur in rec.step_durations_ms.items():
                per_step_dur.setdefault(sid, []).append(dur)

        step_metrics: dict[str, StepMetric] = {}
        for sid, statuses in per_step_status.items():
            durs = per_step_dur.get(sid, [])
            step_metrics[sid] = StepMetric(
                step_id=sid,
                executions=len(statuses),
                succeeded=sum(1 for s in statuses if s == StepStatus.SUCCEEDED.value),
                failed=sum(1 for s in statuses if s == StepStatus.FAILED.value),
                skipped=sum(1 for s in statuses if s == StepStatus.SKIPPED.value),
                avg_duration_ms=(sum(durs) / len(durs)) if durs else 0.0,
                p95_duration_ms=_percentile(durs, 95.0),
            )

        return WorkflowMetrics(
            workflow_id=workflow_id,
            total_runs=total,
            succeeded_runs=succeeded,
            failed_runs=failed,
            partial_runs=partial,
            success_rate=(succeeded / total) if total else 0.0,
            avg_duration_ms=(sum(durations) / total) if total else 0.0,
            p95_duration_ms=_percentile(durations, 95.0),
            step_metrics=step_metrics,
        )

    def _load(self) -> None:
        assert self._path is not None
        with self._path.open("r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                self._records.append(RunRecord.from_dict(json.loads(text)))
        if len(self._records) > self._max_records:
            self._records = self._records[-self._max_records :]
