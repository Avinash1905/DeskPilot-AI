"""Event pattern matching and polling file-change triggers for DeskPilot workflows."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import fnmatch
import hashlib
from pathlib import Path
from typing import Any, Callable


class TriggerType(str, Enum):
    """Supported event source categories for workflow triggers."""

    EVENT = "event"
    FILE_CHANGE = "file_change"
    APP_FOCUS = "app_focus"
    CLIPBOARD = "clipboard"
    WEBHOOK = "webhook"


class FileChangeKind(str, Enum):
    """Type of change observed while polling a watched path."""

    CREATED = "created"
    MODIFIED = "modified"
    DELETED = "deleted"


@dataclass(frozen=True, slots=True)
class TriggerEvent:
    """Normalized event emitted by a trigger source."""

    event_name: str
    trigger_type: TriggerType
    payload: dict[str, Any] = field(default_factory=dict)
    source: str = "system"
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    """Lightweight fingerprint of a file used for polling change detection."""

    path: str
    size: int
    mtime_ns: int
    sha256: str


@dataclass(slots=True)
class TriggerRule:
    """Declarative rule associating an event pattern and filters with a workflow."""

    rule_id: str
    workflow_id: str
    trigger_type: TriggerType
    event_pattern: str = "*"
    path_glob: str | None = None
    payload_filters: dict[str, Any] = field(default_factory=dict)
    cooldown_seconds: float = 0.0
    enabled: bool = True
    _last_fired: float | None = field(default=None, repr=False)

    def matches_event(self, event: TriggerEvent) -> bool:
        """Return True if ``event`` satisfies this rule's type, pattern, and filters."""
        if not self.enabled:
            return False
        if event.trigger_type != self.trigger_type:
            return False
        if not fnmatch.fnmatchcase(event.event_name, self.event_pattern):
            return False
        if self.path_glob is not None:
            candidate = str(event.payload.get("path", ""))
            if not fnmatch.fnmatchcase(candidate, self.path_glob):
                return False
        for key, expected in self.payload_filters.items():
            if event.payload.get(key) != expected:
                return False
        return True

    def can_fire(self, now_monotonic: float) -> bool:
        """Return True if the rule cooldown window has elapsed."""
        if self._last_fired is None or self.cooldown_seconds <= 0.0:
            return True
        return (now_monotonic - self._last_fired) >= self.cooldown_seconds

    def mark_fired(self, now_monotonic: float) -> None:
        """Record the timestamp of the most recent firing."""
        self._last_fired = now_monotonic


class EventPatternMatcher:
    """Evaluates a collection of trigger rules against incoming events."""

    def __init__(self, rules: list[TriggerRule] | None = None) -> None:
        self._rules: dict[str, TriggerRule] = {}
        for rule in rules or []:
            self.add_rule(rule)

    def add_rule(self, rule: TriggerRule) -> None:
        """Register or replace a trigger rule."""
        self._rules[rule.rule_id] = rule

    def remove_rule(self, rule_id: str) -> bool:
        """Remove a rule by ID, returning True if it existed."""
        return self._rules.pop(rule_id, None) is not None

    def match(self, event: TriggerEvent, *, now_monotonic: float = 0.0) -> list[TriggerRule]:
        """Return all enabled rules matching ``event`` outside their cooldown."""
        matched: list[TriggerRule] = []
        for rule in self._rules.values():
            if rule.matches_event(event) and rule.can_fire(now_monotonic):
                rule.mark_fired(now_monotonic)
                matched.append(rule)
        return matched


def _snapshot_file(path: Path) -> FileSnapshot:
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return FileSnapshot(
        path=str(path),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        sha256=digest.hexdigest(),
    )


class FileChangeWatcher:
    """Polling watcher that diffs directory snapshots into ``TriggerEvent`` objects."""

    def __init__(self, root: Path, *, pattern: str = "*", recursive: bool = True) -> None:
        self._root = Path(root)
        self._pattern = pattern
        self._recursive = recursive
        self._snapshots: dict[str, FileSnapshot] = {}

    def prime(self) -> int:
        """Capture the initial baseline snapshot without emitting events."""
        self._snapshots = self._scan()
        return len(self._snapshots)

    def poll(self) -> list[TriggerEvent]:
        """Compare current disk state with the prior snapshot and return change events."""
        current = self._scan()
        events: list[TriggerEvent] = []

        for path_str, snap in sorted(current.items()):
            prev = self._snapshots.get(path_str)
            if prev is None:
                events.append(self._make_event(FileChangeKind.CREATED, snap))
            elif prev.sha256 != snap.sha256 or prev.size != snap.size:
                events.append(self._make_event(FileChangeKind.MODIFIED, snap))

        for path_str in sorted(set(self._snapshots) - set(current)):
            events.append(
                TriggerEvent(
                    event_name=f"file.{FileChangeKind.DELETED.value}",
                    trigger_type=TriggerType.FILE_CHANGE,
                    payload={"path": path_str, "change": FileChangeKind.DELETED.value},
                    source=str(self._root),
                )
            )

        self._snapshots = current
        return events

    def _scan(self) -> dict[str, FileSnapshot]:
        if not self._root.exists():
            return {}
        iterator = self._root.rglob(self._pattern) if self._recursive else self._root.glob(self._pattern)
        found: dict[str, FileSnapshot] = {}
        for candidate in iterator:
            if candidate.is_file():
                try:
                    found[str(candidate)] = _snapshot_file(candidate)
                except OSError:
                    continue
        return found

    def _make_event(self, kind: FileChangeKind, snap: FileSnapshot) -> TriggerEvent:
        return TriggerEvent(
            event_name=f"file.{kind.value}",
            trigger_type=TriggerType.FILE_CHANGE,
            payload={
                "path": snap.path,
                "change": kind.value,
                "size": snap.size,
                "sha256": snap.sha256,
            },
            source=str(self._root),
        )


class TriggerRegistry:
    """Dispatches incoming trigger events to matching workflow callbacks."""

    def __init__(self) -> None:
        self._matcher = EventPatternMatcher()
        self._handlers: list[Callable[[TriggerRule, TriggerEvent], None]] = []

    def register(self, rule: TriggerRule) -> None:
        """Add a trigger rule to the registry."""
        self._matcher.add_rule(rule)

    def unregister(self, rule_id: str) -> bool:
        """Remove a registered rule by ID."""
        return self._matcher.remove_rule(rule_id)

    def subscribe(self, handler: Callable[[TriggerRule, TriggerEvent], None]) -> None:
        """Attach a listener invoked whenever a rule matches an event."""
        self._handlers.append(handler)

    def emit(self, event: TriggerEvent, *, now_monotonic: float = 0.0) -> list[str]:
        """Match ``event`` against rules, notify listeners, and return workflow IDs."""
        matched = self._matcher.match(event, now_monotonic=now_monotonic)
        for rule in matched:
            for handler in self._handlers:
                handler(rule, event)
        return [rule.workflow_id for rule in matched]
