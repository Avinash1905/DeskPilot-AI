"""Atomic task checkpoint and resume manager for DeskPilot-AI agents."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


class CheckpointIntegrityError(ValueError):
    """Raised when a checkpoint fails checksum verification."""


@dataclass(frozen=True)
class CheckpointRecord:
    """Serialized snapshot of an agent task's resumable state."""

    task_id: str
    step_index: int
    status: str
    state: dict[str, Any]
    checksum: str
    created_at: str
    note: str = ""


def _compute_checksum(task_id: str, step_index: int, status: str, state: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {"task_id": task_id, "step_index": step_index, "status": status, "state": state},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _safe_id(raw: str) -> str:
    cleaned = "".join(ch for ch in raw.strip() if ch.isalnum() or ch in ("-", "_"))
    if not cleaned:
        raise ValueError(f"Invalid task_id: {raw!r}")
    return cleaned


class CheckpointManager:
    """Persists, verifies, lists, and resumes task execution checkpoints."""

    def __init__(self, store_dir: Path, *, max_per_task: int = 20) -> None:
        if max_per_task < 1:
            raise ValueError("max_per_task must be >= 1.")
        self._store_dir = Path(store_dir).resolve()
        self._store_dir.mkdir(parents=True, exist_ok=True)
        self._max_per_task = max_per_task

    def save(
        self,
        task_id: str,
        step_index: int,
        state: Mapping[str, Any],
        *,
        status: str = "running",
        note: str = "",
    ) -> CheckpointRecord:
        """Write a verified checkpoint atomically and prune old entries."""
        safe_task = _safe_id(task_id)
        if step_index < 0:
            raise ValueError("step_index must be >= 0.")
        state_copy = json.loads(json.dumps(dict(state), default=str))
        checksum = _compute_checksum(safe_task, step_index, status, state_copy)
        record = CheckpointRecord(
            task_id=safe_task,
            step_index=step_index,
            status=status,
            state=state_copy,
            checksum=checksum,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            note=note.strip(),
        )
        task_dir = self._task_dir(safe_task)
        task_dir.mkdir(parents=True, exist_ok=True)
        path = task_dir / f"step_{step_index:05d}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(record), indent=2), encoding="utf-8")
        tmp.replace(path)
        self.prune(safe_task, keep_last=self._max_per_task)
        return record

    def load(
        self,
        task_id: str,
        step_index: int,
        *,
        verify: bool = True,
    ) -> CheckpointRecord:
        """Load a specific checkpoint and optionally verify its checksum."""
        safe_task = _safe_id(task_id)
        path = self._task_dir(safe_task) / f"step_{step_index:05d}.json"
        if not path.exists():
            raise FileNotFoundError(f"Checkpoint not found: {safe_task} step {step_index}")
        return self._read_file(path, verify=verify)

    def load_latest(self, task_id: str, *, verify: bool = True) -> CheckpointRecord | None:
        """Return the highest-step checkpoint for a task, or None if absent."""
        files = self._checkpoint_files(_safe_id(task_id))
        if not files:
            return None
        return self._read_file(files[-1], verify=verify)

    def list_checkpoints(self, task_id: str) -> list[CheckpointRecord]:
        """List all checkpoints for a task in ascending step order."""
        return [self._read_file(path, verify=False) for path in self._checkpoint_files(_safe_id(task_id))]

    def list_resumable_tasks(self) -> list[CheckpointRecord]:
        """Return latest checkpoints for tasks whose status is not completed."""
        resumable: list[CheckpointRecord] = []
        for child in sorted(self._store_dir.iterdir()):
            if not child.is_dir():
                continue
            latest = self.load_latest(child.name, verify=False)
            if latest is not None and latest.status not in ("completed", "cancelled"):
                resumable.append(latest)
        return resumable

    def delete_after(self, task_id: str, step_index: int) -> int:
        """Roll back by deleting all checkpoints strictly newer than step_index."""
        removed = 0
        for path in self._checkpoint_files(_safe_id(task_id)):
            step_no = self._parse_step_num(path)
            if step_no > step_index:
                path.unlink()
                removed += 1
        return removed

    def prune(self, task_id: str, *, keep_last: int = 10) -> int:
        """Delete oldest checkpoints for a task beyond keep_last."""
        if keep_last < 1:
            raise ValueError("keep_last must be >= 1.")
        files = self._checkpoint_files(_safe_id(task_id))
        to_remove = files[:-keep_last] if len(files) > keep_last else []
        for path in to_remove:
            path.unlink()
        return len(to_remove)

    def clear_task(self, task_id: str) -> int:
        """Delete all checkpoints belonging to a task."""
        files = self._checkpoint_files(_safe_id(task_id))
        for path in files:
            path.unlink()
        task_dir = self._task_dir(_safe_id(task_id))
        if task_dir.exists() and not any(task_dir.iterdir()):
            task_dir.rmdir()
        return len(files)

    def _task_dir(self, safe_task: str) -> Path:
        return self._store_dir / safe_task

    def _checkpoint_files(self, safe_task: str) -> list[Path]:
        task_dir = self._task_dir(safe_task)
        if not task_dir.exists():
            return []
        return sorted(task_dir.glob("step_*.json"), key=self._parse_step_num)

    @staticmethod
    def _parse_step_num(path: Path) -> int:
        return int(path.stem.split("_", 1)[1])

    @staticmethod
    def _read_file(path: Path, *, verify: bool) -> CheckpointRecord:
        raw = json.loads(path.read_text(encoding="utf-8"))
        record = CheckpointRecord(
            task_id=str(raw["task_id"]),
            step_index=int(raw["step_index"]),
            status=str(raw["status"]),
            state=dict(raw.get("state", {})),
            checksum=str(raw["checksum"]),
            created_at=str(raw["created_at"]),
            note=str(raw.get("note", "")),
        )
        if verify:
            expected = _compute_checksum(
                record.task_id, record.step_index, record.status, record.state
            )
            if record.checksum != expected:
                raise CheckpointIntegrityError(
                    f"Checksum mismatch for {record.task_id} step {record.step_index}."
                )
        return record
