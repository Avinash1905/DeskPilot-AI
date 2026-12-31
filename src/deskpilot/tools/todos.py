"""Local todo and priority list manager for DeskPilot-AI."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any, Mapping, Sequence


class Priority(IntEnum):
    """Task urgency level ordered from highest (1) to lowest (4)."""

    CRITICAL = 1
    HIGH = 2
    MEDIUM = 3
    LOW = 4


class TodoStatus(str, Enum):
    """Lifecycle states for a todo item."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    CANCELLED = "cancelled"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class TodoItem:
    """Single task entry managed by TodoManager."""

    item_id: int
    title: str
    priority: Priority = Priority.MEDIUM
    status: TodoStatus = TodoStatus.PENDING
    tags: list[str] = field(default_factory=list)
    due_date: str | None = None
    notes: str = ""
    created_at: str = field(default_factory=_now_iso)
    completed_at: str | None = None

    def is_overdue(self, today: date | None = None) -> bool:
        """Return True when an unfinished task is past its due date."""
        if self.status in (TodoStatus.DONE, TodoStatus.CANCELLED) or not self.due_date:
            return False
        ref = today or date.today()
        return date.fromisoformat(self.due_date) < ref

    def to_dict(self) -> dict[str, Any]:
        """Serialize item to a JSON-compatible dictionary."""
        return {
            "item_id": self.item_id,
            "title": self.title,
            "priority": int(self.priority),
            "status": self.status.value,
            "tags": list(self.tags),
            "due_date": self.due_date,
            "notes": self.notes,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TodoItem:
        """Deserialize a todo item from a mapping."""
        return cls(
            item_id=int(data["item_id"]),
            title=str(data["title"]),
            priority=Priority(int(data.get("priority", Priority.MEDIUM))),
            status=TodoStatus(str(data.get("status", TodoStatus.PENDING.value))),
            tags=[str(t).lower() for t in data.get("tags", [])],
            due_date=data.get("due_date"),
            notes=str(data.get("notes", "")),
            created_at=str(data.get("created_at", _now_iso())),
            completed_at=data.get("completed_at"),
        )


@dataclass(frozen=True)
class TodoFilter:
    """Criteria used to narrow listed todos."""

    statuses: tuple[TodoStatus, ...] | None = None
    max_priority: Priority | None = None
    tag: str | None = None
    overdue_only: bool = False
    query: str | None = None


class TodoManager:
    """Manages local todo items with optional JSON persistence."""

    def __init__(self, store_path: Path | None = None) -> None:
        self._store_path = store_path
        self._items: dict[int, TodoItem] = {}
        self._next_id = 1
        if self._store_path is not None and self._store_path.exists():
            self.load()

    def add(
        self,
        title: str,
        *,
        priority: Priority = Priority.MEDIUM,
        tags: Sequence[str] = (),
        due_date: str | date | None = None,
        notes: str = "",
    ) -> TodoItem:
        """Create and add a new todo item."""
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("Todo title must not be empty.")
        normalized_due = self._normalize_due_date(due_date)
        item = TodoItem(
            item_id=self._next_id,
            title=cleaned,
            priority=Priority(priority),
            tags=sorted({t.strip().lower() for t in tags if t.strip()}),
            due_date=normalized_due,
            notes=notes.strip(),
        )
        self._items[item.item_id] = item
        self._next_id += 1
        return item

    def get(self, item_id: int) -> TodoItem:
        """Return a todo item by ID."""
        if item_id not in self._items:
            raise KeyError(f"Unknown todo item_id: {item_id}")
        return self._items[item_id]

    def update(
        self,
        item_id: int,
        *,
        title: str | None = None,
        priority: Priority | None = None,
        status: TodoStatus | None = None,
        tags: Sequence[str] | None = None,
        due_date: str | date | None = ...,  # type: ignore[assignment]
        notes: str | None = None,
    ) -> TodoItem:
        """Modify fields on an existing todo item."""
        item = self.get(item_id)
        if title is not None:
            if not title.strip():
                raise ValueError("Todo title must not be empty.")
            item.title = title.strip()
        if priority is not None:
            item.priority = Priority(priority)
        if status is not None:
            item.status = TodoStatus(status)
            item.completed_at = _now_iso() if item.status == TodoStatus.DONE else None
        if tags is not None:
            item.tags = sorted({t.strip().lower() for t in tags if t.strip()})
        if due_date is not ...:
            item.due_date = self._normalize_due_date(due_date)
        if notes is not None:
            item.notes = notes.strip()
        return item

    def complete(self, item_id: int) -> TodoItem:
        """Mark a todo as done."""
        return self.update(item_id, status=TodoStatus.DONE)

    def reopen(self, item_id: int) -> TodoItem:
        """Reopen a completed or cancelled todo."""
        return self.update(item_id, status=TodoStatus.PENDING)

    def delete(self, item_id: int) -> TodoItem:
        """Remove and return a todo item."""
        if item_id not in self._items:
            raise KeyError(f"Unknown todo item_id: {item_id}")
        return self._items.pop(item_id)

    def list_items(
        self,
        criteria: TodoFilter | None = None,
        *,
        today: date | None = None,
    ) -> list[TodoItem]:
        """List tasks filtered and sorted by priority, due date, and ID."""
        ref_date = today or date.today()
        flt = criteria or TodoFilter()
        results: list[TodoItem] = []
        for item in self._items.values():
            if flt.statuses is not None and item.status not in flt.statuses:
                continue
            if flt.max_priority is not None and item.priority > flt.max_priority:
                continue
            if flt.tag is not None and flt.tag.strip().lower() not in item.tags:
                continue
            if flt.overdue_only and not item.is_overdue(ref_date):
                continue
            if flt.query:
                needle = flt.query.strip().lower()
                haystack = f"{item.title} {item.notes} {' '.join(item.tags)}".lower()
                if needle not in haystack:
                    continue
            results.append(item)
        results.sort(
            key=lambda i: (
                i.status in (TodoStatus.DONE, TodoStatus.CANCELLED),
                int(i.priority),
                i.due_date or "9999-12-31",
                i.item_id,
            )
        )
        return results

    def summary(self, *, today: date | None = None) -> dict[str, int]:
        """Compute aggregate counts by status and overdue state."""
        ref = today or date.today()
        counts = {status.value: 0 for status in TodoStatus}
        overdue = 0
        for item in self._items.values():
            counts[item.status.value] += 1
            if item.is_overdue(ref):
                overdue += 1
        counts["overdue"] = overdue
        counts["total"] = len(self._items)
        return counts

    def export_markdown(self, *, include_done: bool = True) -> str:
        """Render the todo list as a GitHub-style markdown checklist."""
        lines = ["# Todos", ""]
        for item in self.list_items():
            if not include_done and item.status == TodoStatus.DONE:
                continue
            mark = "x" if item.status == TodoStatus.DONE else " "
            due = f" (due {item.due_date})" if item.due_date else ""
            tags = f" {' '.join('#' + t for t in item.tags)}" if item.tags else ""
            lines.append(f"- [{mark}] [{item.priority.name}] {item.title}{due}{tags}")
        return "\n".join(lines) + "\n"

    def save(self, path: Path | None = None) -> Path:
        """Persist all todo items to JSON atomically."""
        target = path or self._store_path
        if target is None:
            raise ValueError("No store_path configured for TodoManager.")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "next_id": self._next_id,
            "items": [item.to_dict() for item in self._items.values()],
        }
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(target)
        return target

    def load(self, path: Path | None = None) -> int:
        """Load todo items from JSON and return count loaded."""
        target = path or self._store_path
        if target is None:
            raise ValueError("No store_path configured for TodoManager.")
        raw = json.loads(target.read_text(encoding="utf-8"))
        self._items = {}
        max_id = 0
        for entry in raw.get("items", []):
            item = TodoItem.from_dict(entry)
            self._items[item.item_id] = item
            max_id = max(max_id, item.item_id)
        self._next_id = max(int(raw.get("next_id", 1)), max_id + 1)
        return len(self._items)

    @staticmethod
    def _normalize_due_date(due_date: str | date | None) -> str | None:
        if due_date is None or due_date == "":
            return None
        if isinstance(due_date, date):
            return due_date.isoformat()
        parsed = date.fromisoformat(due_date.strip())
        return parsed.isoformat()
