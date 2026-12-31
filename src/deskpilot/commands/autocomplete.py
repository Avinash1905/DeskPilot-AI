"""Fuzzy command autocomplete ranker with match highlighting and frequency boosts."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

_WORD_BOUNDARIES = frozenset({" ", "-", "_", ".", "/", ":"})


@dataclass(frozen=True, slots=True)
class AutocompleteCandidate:
    """An indexable command or action suggestion."""

    text: str
    description: str = ""
    category: str = "general"
    usage_count: int = 0
    tags: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class RankedSuggestion:
    """Scored autocomplete suggestion with matched character positions."""

    candidate: AutocompleteCandidate
    score: float
    match_indices: tuple[int, ...]


def fuzzy_score(query: str, target: str) -> tuple[float, tuple[int, ...]] | None:
    """Compute a fuzzy subsequence match score and matched indices.

    Returns None when query is not a subsequence of target.
    """
    if not query:
        return 0.0, ()

    q = query.lower()
    t = target.lower()
    if q == t:
        return 100.0, tuple(range(len(target)))

    indices: list[int] = []
    pos = 0
    for ch in q:
        found = t.find(ch, pos)
        if found == -1:
            return None
        indices.append(found)
        pos = found + 1

    score = 0.0
    if t.startswith(q):
        score += 40.0
    elif q in t:
        score += 22.0

    prev_idx = -2
    for idx in indices:
        score += 4.0
        if idx == 0:
            score += 8.0
        elif target[idx - 1] in _WORD_BOUNDARIES:
            score += 6.0
        elif target[idx].isupper() and idx > 0 and target[idx - 1].islower():
            score += 5.0
        if idx == prev_idx + 1:
            score += 6.0
        else:
            gap = idx - prev_idx - 1
            if prev_idx >= 0:
                score -= min(gap * 0.5, 4.0)
        prev_idx = idx

    # Slightly favor shorter, tighter matches
    length_penalty = max(0, len(target) - len(query)) * 0.15
    score -= length_penalty
    return round(score, 4), tuple(indices)


def highlight_match(text: str, indices: tuple[int, ...], *, open_tag: str = "[", close_tag: str = "]") -> str:
    """Highlight matched character positions in a suggestion label."""
    if not indices:
        return text
    index_set = set(indices)
    out: list[str] = []
    for pos, ch in enumerate(text):
        if pos in index_set:
            out.append(f"{open_tag}{ch}{close_tag}")
        else:
            out.append(ch)
    return "".join(out)


class AutocompleteRanker:
    """Indexes command candidates and ranks fuzzy autocomplete matches."""

    def __init__(self, candidates: Iterable[AutocompleteCandidate] = ()) -> None:
        self._candidates: dict[str, AutocompleteCandidate] = {}
        for item in candidates:
            self.add(item)

    def add(self, candidate: AutocompleteCandidate) -> None:
        """Add or update a command candidate."""
        self._candidates[candidate.text] = candidate

    def register(
        self,
        text: str,
        *,
        description: str = "",
        category: str = "general",
        usage_count: int = 0,
        tags: set[str] | frozenset[str] | None = None,
    ) -> AutocompleteCandidate:
        """Convenience helper to create and register a candidate."""
        candidate = AutocompleteCandidate(
            text=text,
            description=description,
            category=category,
            usage_count=usage_count,
            tags=frozenset(tags) if tags else frozenset(),
        )
        self.add(candidate)
        return candidate

    def record_usage(self, text: str) -> None:
        """Increment usage count for an existing candidate."""
        existing = self._candidates.get(text)
        if existing is None:
            return
        self._candidates[text] = AutocompleteCandidate(
            text=existing.text,
            description=existing.description,
            category=existing.category,
            usage_count=existing.usage_count + 1,
            tags=existing.tags,
        )

    def remove(self, text: str) -> bool:
        """Remove a candidate by exact command text."""
        return self._candidates.pop(text, None) is not None

    def suggest(
        self,
        query: str,
        *,
        limit: int = 10,
        category: str | None = None,
    ) -> list[RankedSuggestion]:
        """Return top-ranked autocomplete suggestions for the given query."""
        if limit <= 0:
            return []
        cleaned = query.strip()
        results: list[RankedSuggestion] = []

        for candidate in self._candidates.values():
            if category is not None and candidate.category != category:
                continue
            freq_boost = min(candidate.usage_count * 1.5, 18.0)
            if not cleaned:
                results.append(RankedSuggestion(candidate=candidate, score=freq_boost, match_indices=()))
                continue

            primary = fuzzy_score(cleaned, candidate.text)
            if primary is not None:
                base_score, indices = primary
                results.append(
                    RankedSuggestion(
                        candidate=candidate,
                        score=round(base_score + freq_boost, 4),
                        match_indices=indices,
                    )
                )
                continue

            desc_match = fuzzy_score(cleaned, candidate.description) if candidate.description else None
            if desc_match is not None:
                results.append(
                    RankedSuggestion(
                        candidate=candidate,
                        score=round(desc_match[0] * 0.4 + freq_boost, 4),
                        match_indices=(),
                    )
                )

        results.sort(key=lambda r: (-r.score, -r.candidate.usage_count, r.candidate.text))
        return results[:limit]

    def __len__(self) -> int:
        return len(self._candidates)
