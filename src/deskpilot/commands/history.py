"""Command history log with search/persistence and undo/redo stacks."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from deskpilot.core.exceptions import DeskPilotError


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """Single recorded command execution entry."""

    raw_command: str
    intent: str
    status: str = "succeeded"
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    duration_ms: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_command": self.raw_command,
            "intent": self.intent,
            "status": self.status,
            "timestamp": self.timestamp,
            "duration_ms": self.duration_ms,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistoryEntry:
        return cls(
            raw_command=str(data["raw_command"]),
            intent=str(data.get("intent", "unknown")),
            status=str(data.get("status", "succeeded")),
            timestamp=str(data.get("timestamp", datetime.now(timezone.utc).isoformat())),
            duration_ms=float(data["duration_ms"]) if data.get("duration_ms") is not None else None,
            metadata=dict(data.get("metadata", {})),
        )


class CommandHistory:
    """Bounded in-memory command history with search and JSONL persistence."""

    def __init__(self, *, max_entries: int = 1000) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self.max_entries = max_entries
        self._entries: deque[HistoryEntry] = deque(maxlen=max_entries)

    def append(
        self,
        raw_command: str,
        intent: str,
        *,
        status: str = "succeeded",
        duration_ms: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> HistoryEntry:
        """Record a new command execution."""
        entry = HistoryEntry(
            raw_command=raw_command,
            intent=intent,
            status=status,
            duration_ms=duration_ms,
            metadata=dict(metadata) if metadata else {},
        )
        self._entries.append(entry)
        return entry

    def recent(self, limit: int = 20) -> list[HistoryEntry]:
        """Return the most recent entries newest-first."""
        if limit <= 0:
            return []
        return list(reversed(list(self._entries)[-limit:]))

    def search(self, query: str, *, limit: int = 20, prefix_only: bool = False) -> list[HistoryEntry]:
        """Search history entries newest-first matching query text."""
        needle = query.strip().lower()
        if not needle:
            return self.recent(limit=limit)
        matches: list[HistoryEntry] = []
        for entry in reversed(self._entries):
            haystack = entry.raw_command.lower()
            matched = haystack.startswith(needle) if prefix_only else needle in haystack
            if matched:
                matches.append(entry)
                if len(matches) >= limit:
                    break
        return matches

    def unique_commands(self, *, limit: int = 50) -> list[str]:
        """Return deduplicated recent raw commands preserving newest-first order."""
        seen: set[str] = set()
        result: list[str] = []
        for entry in reversed(self._entries):
            if entry.raw_command not in seen:
                seen.add(entry.raw_command)
                result.append(entry.raw_command)
                if len(result) >= limit:
                    break
        return result

    def save_jsonl(self, path: Path | str) -> int:
        """Write history entries as JSON Lines."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(e.to_dict(), ensure_ascii=False) for e in self._entries]
        target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return len(lines)

    def load_jsonl(self, path: Path | str) -> int:
        """Load history entries from a JSON Lines file."""
        target = Path(path)
        if not target.is_file():
            return 0
        count = 0
        for line in target.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            payload = json.loads(stripped)
            self._entries.append(HistoryEntry.from_dict(payload))
            count += 1
        return count

    def clear(self) -> None:
        """Clear all recorded history entries."""
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(frozen=True, slots=True)
class UndoAction:
    """Represents a reversible operation with paired undo and redo callables."""

    label: str
    undo_fn: Callable[[], Any]
    redo_fn: Callable[[], Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class UndoStack:
    """Bounded undo/redo stack executing reversible command callbacks."""

    def __init__(self, *, max_depth: int = 100) -> None:
        if max_depth <= 0:
            raise ValueError("max_depth must be positive")
        self.max_depth = max_depth
        self._undo: deque[UndoAction] = deque(maxlen=max_depth)
        self._redo: deque[UndoAction] = deque(maxlen=max_depth)

    def push(
        self,
        label: str,
        undo_fn: Callable[[], Any],
        *,
        redo_fn: Callable[[], Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> UndoAction:
        """Record a reversible action and clear the redo branch."""
        action = UndoAction(
            label=label,
            undo_fn=undo_fn,
            redo_fn=redo_fn,
            metadata=dict(metadata) if metadata else {},
        )
        self._undo.append(action)
        self._redo.clear()
        return action

    def undo(self) -> tuple[UndoAction, Any]:
        """Pop and revert the most recent action."""
        if not self._undo:
            raise DeskPilotError("Nothing to undo", code="UNDO_EMPTY")
        action = self._undo.pop()
        result = action.undo_fn()
        if action.redo_fn is not None:
            self._redo.append(action)
        return action, result

    def redo(self) -> tuple[UndoAction, Any]:
        """Re-apply the most recently undone action."""
        if not self._redo:
            raise DeskPilotError("Nothing to redo", code="REDO_EMPTY")
        action = self._redo.pop()
        if action.redo_fn is None:
            raise DeskPilotError(f"Action '{action.label}' does not support redo", code="REDO_UNSUPPORTED")
        result = action.redo_fn()
        self._undo.append(action)
        return action, result

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def peek_undo(self) -> UndoAction | None:
        return self._undo[-1] if self._undo else None

    def peek_redo(self) -> UndoAction | None:
        return self._redo[-1] if self._redo else None

    def undo_labels(self) -> list[str]:
        """Return undo stack labels newest-first."""
        return [a.label for a in reversed(self._undo)]

    def clear(self) -> None:
        """Clear both undo and redo stacks."""
        self._undo.clear()
        self._redo.clear()
