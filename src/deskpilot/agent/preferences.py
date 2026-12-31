"""User preference storage and habit learning tracker for DeskPilot-AI."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _time_bucket(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


@dataclass(frozen=True)
class HabitEvent:
    """Single observed user action logged for pattern discovery."""

    action: str
    context: str
    hour: int
    weekday: int
    timestamp: str


@dataclass(frozen=True)
class HabitInsight:
    """Detected recurring habit with frequency and confidence score."""

    action: str
    time_bucket: str
    count: int
    confidence: float
    common_context: str


class PreferenceTracker:
    """Stores explicit preferences and learns recurring user habits."""

    def __init__(self, store_path: Path | None = None, *, max_events: int = 1000) -> None:
        self._store_path = store_path
        self._max_events = max(10, max_events)
        self._preferences: dict[str, Any] = {}
        self._events: list[HabitEvent] = []
        if self._store_path is not None and self._store_path.exists():
            self.load()

    def set_preference(self, key: str, value: Any) -> None:
        """Store an explicit user preference value."""
        cleaned = key.strip()
        if not cleaned:
            raise ValueError("Preference key must not be empty.")
        self._preferences[cleaned] = value

    def get_preference(self, key: str, default: Any = None) -> Any:
        """Retrieve an explicit user preference with optional default."""
        return self._preferences.get(key.strip(), default)

    def all_preferences(self) -> dict[str, Any]:
        """Return a shallow copy of all explicit preferences."""
        return dict(self._preferences)

    def record_action(
        self,
        action: str,
        *,
        context: str = "general",
        when: datetime | None = None,
    ) -> HabitEvent:
        """Log an observed action occurrence for habit learning."""
        ts = when or datetime.now(timezone.utc)
        event = HabitEvent(
            action=action.strip().lower(),
            context=context.strip().lower() or "general",
            hour=ts.hour,
            weekday=ts.weekday(),
            timestamp=ts.isoformat(timespec="seconds"),
        )
        self._events.append(event)
        if len(self._events) > self._max_events:
            del self._events[: len(self._events) - self._max_events]
        return event

    def top_actions(self, *, limit: int = 5, context: str | None = None) -> list[tuple[str, int]]:
        """Return the most frequently recorded actions."""
        wanted = context.strip().lower() if context else None
        counts = Counter(
            ev.action for ev in self._events if wanted is None or ev.context == wanted
        )
        return counts.most_common(max(1, limit))

    def detect_habits(
        self,
        *,
        min_count: int = 3,
        time_bucket: str | None = None,
    ) -> list[HabitInsight]:
        """Identify recurring action/time-of-day routines with confidence."""
        buckets: dict[tuple[str, str], list[HabitEvent]] = defaultdict(list)
        bucket_totals: Counter[str] = Counter()
        for ev in self._events:
            bucket = _time_bucket(ev.hour)
            bucket_totals[bucket] += 1
            buckets[(ev.action, bucket)].append(ev)

        insights: list[HabitInsight] = []
        for (action, bucket), events in buckets.items():
            if time_bucket is not None and bucket != time_bucket.lower():
                continue
            count = len(events)
            if count < min_count:
                continue
            ctx_counts = Counter(ev.context for ev in events)
            common_ctx = ctx_counts.most_common(1)[0][0]
            confidence = round(min(1.0, count / max(1, bucket_totals[bucket])), 3)
            insights.append(
                HabitInsight(
                    action=action,
                    time_bucket=bucket,
                    count=count,
                    confidence=confidence,
                    common_context=common_ctx,
                )
            )
        insights.sort(key=lambda h: (-h.count, -h.confidence, h.action))
        return insights

    def recommend_for_hour(self, hour: int, *, limit: int = 3) -> list[HabitInsight]:
        """Return top habits typically performed during the given hour's bucket."""
        bucket = _time_bucket(hour % 24)
        return self.detect_habits(min_count=2, time_bucket=bucket)[: max(1, limit)]

    def save(self, path: Path | None = None) -> Path:
        """Persist preferences and observed habit events atomically to JSON."""
        target = path or self._store_path
        if target is None:
            raise ValueError("No store_path configured for PreferenceTracker.")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "preferences": self._preferences,
            "events": [asdict(ev) for ev in self._events],
        }
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(target)
        return target

    def load(self, path: Path | None = None) -> int:
        """Load preferences and habit events from JSON."""
        target = path or self._store_path
        if target is None:
            raise ValueError("No store_path configured for PreferenceTracker.")
        raw = json.loads(target.read_text(encoding="utf-8"))
        self._preferences = dict(raw.get("preferences", {}))
        self._events = [
            HabitEvent(
                action=str(item["action"]),
                context=str(item.get("context", "general")),
                hour=int(item["hour"]),
                weekday=int(item.get("weekday", 0)),
                timestamp=str(item["timestamp"]),
            )
            for item in raw.get("events", [])
        ]
        return len(self._events)

    def clear_events(self) -> None:
        """Erase recorded habit events while preserving explicit preferences."""
        self._events.clear()
