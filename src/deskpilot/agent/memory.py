"""Working and episodic memory stores for DeskPilot-AI agents."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

_WORD_RE = re.compile(r"[a-z0-9]{2,}")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _terms(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


@dataclass(frozen=True)
class MemoryEntry:
    """Single item stored inside short-term working memory."""

    role: str
    content: str
    importance: float = 0.5
    tags: tuple[str, ...] = ()
    timestamp: str = field(default_factory=_utc_now)


@dataclass(frozen=True)
class Episode:
    """Completed task summary stored inside long-term episodic memory."""

    episode_id: str
    goal: str
    summary: str
    outcome: str
    success: bool
    tags: tuple[str, ...] = ()
    created_at: str = field(default_factory=_utc_now)


class WorkingMemory:
    """Bounded step buffer that preserves high-importance entries on eviction."""

    def __init__(self, max_items: int = 30, *, pin_threshold: float = 0.9) -> None:
        if max_items < 1:
            raise ValueError("max_items must be >= 1.")
        self._max_items = max_items
        self._pin_threshold = pin_threshold
        self._entries: list[MemoryEntry] = []

    def add(
        self,
        role: str,
        content: str,
        *,
        importance: float = 0.5,
        tags: Sequence[str] = (),
    ) -> MemoryEntry:
        """Append a memory entry, evicting lowest-priority unpinned items when full."""
        clamped = max(0.0, min(1.0, float(importance)))
        entry = MemoryEntry(
            role=role.strip() or "system",
            content=content,
            importance=clamped,
            tags=tuple(t.strip().lower() for t in tags if t.strip()),
        )
        self._entries.append(entry)
        self._evict_if_needed()
        return entry

    def recent(self, limit: int | None = None) -> list[MemoryEntry]:
        """Return entries in chronological order."""
        if limit is None:
            return list(self._entries)
        return self._entries[-max(0, limit):]

    def search(self, query: str, *, limit: int = 5) -> list[MemoryEntry]:
        """Return entries ranked by token overlap and importance."""
        q_terms = _terms(query)
        if not q_terms:
            return self.recent(limit)
        scored: list[tuple[float, MemoryEntry]] = []
        for entry in self._entries:
            overlap = len(q_terms & _terms(entry.content))
            if overlap > 0:
                score = overlap + entry.importance
                scored.append((score, entry))
        scored.sort(key=lambda pair: -pair[0])
        return [item for _, item in scored[: max(1, limit)]]

    def format_transcript(self, *, limit: int | None = None) -> str:
        """Render working memory entries into a compact text transcript."""
        return "\n".join(f"[{e.role}] {e.content}" for e in self.recent(limit))

    def clear(self, *, keep_pinned: bool = False) -> None:
        """Clear memory entries, optionally keeping pinned items."""
        if keep_pinned:
            self._entries = [e for e in self._entries if e.importance >= self._pin_threshold]
        else:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    def _evict_if_needed(self) -> None:
        while len(self._entries) > self._max_items:
            evict_idx = next(
                (i for i, e in enumerate(self._entries) if e.importance < self._pin_threshold),
                0,
            )
            self._entries.pop(evict_idx)


class EpisodicMemory:
    """Long-term searchable store of past agent episodes."""

    def __init__(self, store_path: Path | None = None, *, max_episodes: int = 500) -> None:
        self._store_path = store_path
        self._max_episodes = max(1, max_episodes)
        self._episodes: list[Episode] = []
        if self._store_path is not None and self._store_path.exists():
            self.load()

    def record(
        self,
        goal: str,
        summary: str,
        outcome: str,
        *,
        success: bool,
        tags: Iterable[str] = (),
    ) -> Episode:
        """Store a new episode and enforce retention limit."""
        episode = Episode(
            episode_id=uuid.uuid4().hex[:10],
            goal=goal.strip(),
            summary=summary.strip(),
            outcome=outcome.strip(),
            success=bool(success),
            tags=tuple(sorted({t.strip().lower() for t in tags if t.strip()})),
        )
        self._episodes.append(episode)
        if len(self._episodes) > self._max_episodes:
            del self._episodes[: len(self._episodes) - self._max_episodes]
        return episode

    def recall(
        self,
        query: str,
        *,
        limit: int = 5,
        success_only: bool = False,
        tag: str | None = None,
    ) -> list[Episode]:
        """Retrieve relevant episodes ranked by lexical overlap and recency."""
        q_terms = _terms(query)
        wanted_tag = tag.strip().lower() if tag else None
        ranked: list[tuple[float, int, Episode]] = []
        for idx, ep in enumerate(self._episodes):
            if success_only and not ep.success:
                continue
            if wanted_tag and wanted_tag not in ep.tags:
                continue
            ep_terms = _terms(f"{ep.goal} {ep.summary} {' '.join(ep.tags)}")
            if q_terms:
                overlap = len(q_terms & ep_terms)
                if overlap == 0:
                    continue
                score = overlap / len(q_terms)
            else:
                score = 0.0
            recency_bonus = (idx + 1) / max(1, len(self._episodes)) * 0.25
            ranked.append((score + recency_bonus, idx, ep))
        ranked.sort(key=lambda item: (-item[0], -item[1]))
        return [ep for _, _, ep in ranked[: max(1, limit)]]

    def save(self, path: Path | None = None) -> Path:
        """Persist episodes to JSON."""
        target = path or self._store_path
        if target is None:
            raise ValueError("No store_path configured for EpisodicMemory.")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(ep) for ep in self._episodes]
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(target)
        return target

    def load(self, path: Path | None = None) -> int:
        """Load episodes from JSON and return count restored."""
        target = path or self._store_path
        if target is None:
            raise ValueError("No store_path configured for EpisodicMemory.")
        raw = json.loads(target.read_text(encoding="utf-8"))
        self._episodes = [
            Episode(
                episode_id=str(item["episode_id"]),
                goal=str(item["goal"]),
                summary=str(item["summary"]),
                outcome=str(item["outcome"]),
                success=bool(item["success"]),
                tags=tuple(str(t) for t in item.get("tags", ())),
                created_at=str(item.get("created_at", _utc_now())),
            )
            for item in raw
        ]
        return len(self._episodes)

    def __len__(self) -> int:
        return len(self._episodes)


class AgentMemory:
    """Facade combining short-term working memory and long-term episodic memory."""

    def __init__(
        self,
        *,
        working_max_items: int = 30,
        episodic_path: Path | None = None,
    ) -> None:
        self.working = WorkingMemory(max_items=working_max_items)
        self.episodic = EpisodicMemory(store_path=episodic_path)

    def commit_episode(
        self,
        goal: str,
        outcome: str,
        *,
        success: bool,
        tags: Sequence[str] = (),
        clear_working: bool = True,
    ) -> Episode:
        """Summarize current working memory into an episode record."""
        summary = self.working.format_transcript(limit=10)
        episode = self.episodic.record(goal, summary, outcome, success=success, tags=tags)
        if clear_working:
            self.working.clear(keep_pinned=True)
        return episode
