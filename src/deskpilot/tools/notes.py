"""Local markdown quick-notes manager for DeskPilot-AI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_BACKLINK_RE = re.compile(r"\[\[([a-zA-Z0-9 _-]+)\]\]")
_FRONTMATTER_BOUNDARY = "---"


def slugify(text: str) -> str:
    """Convert arbitrary note titles into filesystem-safe slugs."""
    lowered = text.strip().lower()
    slug = _SLUG_CLEAN_RE.sub("-", lowered).strip("-")
    return slug or "untitled"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class NoteEntry:
    """Structured representation of a markdown note with metadata."""

    slug: str
    title: str
    body: str
    tags: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    path: Path | None = None

    @property
    def backlinks(self) -> list[str]:
        """Return unique normalized wiki-links referenced in the note body."""
        found: list[str] = []
        seen: set[str] = set()
        for raw in _BACKLINK_RE.findall(self.body):
            target = slugify(raw)
            if target not in seen:
                seen.add(target)
                found.append(target)
        return found

    def to_markdown(self) -> str:
        """Render the note with a simple YAML-compatible frontmatter block."""
        unique_tags = sorted({t.strip().lower() for t in self.tags if t.strip()})
        tag_line = ", ".join(unique_tags)
        header = [
            _FRONTMATTER_BOUNDARY,
            f"title: {self.title}",
            f"tags: [{tag_line}]",
            f"created_at: {self.created_at}",
            f"updated_at: {self.updated_at}",
            _FRONTMATTER_BOUNDARY,
            "",
        ]
        return "\n".join(header) + self.body.rstrip() + "\n"

    @classmethod
    def from_markdown(cls, slug: str, text: str, path: Path | None = None) -> NoteEntry:
        """Parse a markdown document with optional frontmatter."""
        lines = text.splitlines()
        meta: dict[str, str] = {}
        body_start = 0
        if lines and lines[0].strip() == _FRONTMATTER_BOUNDARY:
            for idx in range(1, len(lines)):
                if lines[idx].strip() == _FRONTMATTER_BOUNDARY:
                    body_start = idx + 1
                    break
                if ":" in lines[idx]:
                    key, value = lines[idx].split(":", 1)
                    meta[key.strip().lower()] = value.strip()
        raw_tags = meta.get("tags", "").strip().strip("[]")
        tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
        body = "\n".join(lines[body_start:]).lstrip("\n")
        title = meta.get("title") or slug.replace("-", " ").title()
        now = _utc_now()
        return cls(
            slug=slug,
            title=title,
            body=body,
            tags=tags,
            created_at=meta.get("created_at", now),
            updated_at=meta.get("updated_at", now),
            path=path,
        )


@dataclass(frozen=True)
class SearchHit:
    """Single full-text search match within a note."""

    slug: str
    title: str
    score: int
    snippet: str


class NoteStore:
    """Filesystem-backed markdown note repository."""

    def __init__(self, root_dir: Path) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root_dir(self) -> Path:
        """Return the directory storing note markdown files."""
        return self._root

    def _note_path(self, slug: str) -> Path:
        safe = slugify(slug)
        target = (self._root / f"{safe}.md").resolve()
        if self._root.resolve() not in target.parents:
            raise ValueError(f"Unsafe note slug: {slug!r}")
        return target

    def _write_atomic(self, path: Path, content: str) -> None:
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(path)

    def create(
        self,
        title: str,
        body: str = "",
        *,
        tags: Sequence[str] = (),
        slug: str | None = None,
        overwrite: bool = False,
    ) -> NoteEntry:
        """Create and persist a new markdown note."""
        note_slug = slugify(slug or title)
        path = self._note_path(note_slug)
        if path.exists() and not overwrite:
            raise FileExistsError(f"Note already exists: {note_slug}")
        now = _utc_now()
        entry = NoteEntry(
            slug=note_slug,
            title=title.strip() or note_slug,
            body=body,
            tags=[t.strip().lower() for t in tags if t.strip()],
            created_at=now,
            updated_at=now,
            path=path,
        )
        self._write_atomic(path, entry.to_markdown())
        return entry

    def get(self, slug: str) -> NoteEntry:
        """Load a note by slug."""
        path = self._note_path(slug)
        if not path.exists():
            raise FileNotFoundError(f"Note not found: {slug}")
        return NoteEntry.from_markdown(slugify(slug), path.read_text(encoding="utf-8"), path)

    def update(
        self,
        slug: str,
        *,
        title: str | None = None,
        body: str | None = None,
        tags: Iterable[str] | None = None,
        append: bool = False,
    ) -> NoteEntry:
        """Update fields on an existing note and save atomically."""
        entry = self.get(slug)
        if title is not None:
            entry.title = title.strip() or entry.title
        if body is not None:
            entry.body = f"{entry.body.rstrip()}\n\n{body.lstrip()}" if append and entry.body.strip() else body
        if tags is not None:
            entry.tags = sorted({t.strip().lower() for t in tags if t.strip()})
        entry.updated_at = _utc_now()
        path = self._note_path(entry.slug)
        self._write_atomic(path, entry.to_markdown())
        entry.path = path
        return entry

    def delete(self, slug: str) -> bool:
        """Delete a note file if present."""
        path = self._note_path(slug)
        if not path.exists():
            return False
        path.unlink()
        return True

    def list_notes(self, *, tag: str | None = None) -> list[NoteEntry]:
        """List all notes ordered by most recently updated."""
        wanted = tag.strip().lower() if tag else None
        notes: list[NoteEntry] = []
        for path in sorted(self._root.glob("*.md")):
            entry = NoteEntry.from_markdown(
                path.stem, path.read_text(encoding="utf-8"), path
            )
            if wanted is None or wanted in entry.tags:
                notes.append(entry)
        notes.sort(key=lambda n: n.updated_at, reverse=True)
        return notes

    def search(self, query: str, *, limit: int = 20) -> list[SearchHit]:
        """Search note titles, tags, and bodies with match scoring."""
        terms = [t for t in query.lower().split() if t]
        if not terms:
            return []
        hits: list[SearchHit] = []
        for note in self.list_notes():
            title_l = note.title.lower()
            body_l = note.body.lower()
            tag_text = " ".join(note.tags)
            score = 0
            for term in terms:
                score += title_l.count(term) * 3
                score += tag_text.count(term) * 2
                score += body_l.count(term)
            if score > 0:
                snippet = self._extract_snippet(note.body, terms[0])
                hits.append(SearchHit(slug=note.slug, title=note.title, score=score, snippet=snippet))
        hits.sort(key=lambda h: (-h.score, h.slug))
        return hits[: max(1, limit)]

    def daily_note(self, target_date: date | None = None) -> NoteEntry:
        """Return or create the markdown daily note for the specified date."""
        day = target_date or date.today()
        slug = f"daily-{day.isoformat()}"
        path = self._note_path(slug)
        if path.exists():
            return self.get(slug)
        return self.create(
            title=f"Daily Note {day.isoformat()}",
            body="## Focus\n- \n\n## Notes\n",
            tags=("daily",),
            slug=slug,
        )

    def incoming_links(self, slug: str) -> list[str]:
        """Find slugs of notes containing a wiki-link to the target slug."""
        target = slugify(slug)
        return [
            note.slug
            for note in self.list_notes()
            if note.slug != target and target in note.backlinks
        ]

    @staticmethod
    def _extract_snippet(body: str, term: str, radius: int = 50) -> str:
        clean = " ".join(body.split())
        if not clean:
            return ""
        idx = clean.lower().find(term)
        if idx == -1:
            return clean[: radius * 2]
        start = max(0, idx - radius)
        end = min(len(clean), idx + len(term) + radius)
        prefix = "..." if start > 0 else ""
        suffix = "..." if end < len(clean) else ""
        return f"{prefix}{clean[start:end]}{suffix}"
