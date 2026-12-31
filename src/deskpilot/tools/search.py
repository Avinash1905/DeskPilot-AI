"""Incremental local file-search indexer for DeskPilot-AI."""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")
_DEFAULT_IGNORES = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache"})
_DEFAULT_TEXT_EXTS = frozenset(
    {".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".ini", ".cfg", ".html", ".css", ".js", ".ts"}
)


def tokenize(text: str) -> list[str]:
    """Split text into lowercase alphanumeric tokens."""
    return _TOKEN_RE.findall(text.lower())


@dataclass(frozen=True)
class IndexedFile:
    """Metadata stored for each indexed file."""

    path: str
    rel_path: str
    name: str
    extension: str
    size_bytes: int
    mtime: float
    line_count: int = 0


@dataclass(frozen=True)
class SearchResult:
    """Ranked match returned by FileIndexer.search."""

    path: str
    rel_path: str
    score: float
    extension: str
    size_bytes: int
    matched_terms: tuple[str, ...]


class FileIndexer:
    """Maintains an in-memory and persistable inverted index over a directory."""

    def __init__(
        self,
        root_dir: Path,
        *,
        ignore_dirs: Iterable[str] = _DEFAULT_IGNORES,
        text_extensions: Iterable[str] = _DEFAULT_TEXT_EXTS,
        max_content_bytes: int = 512 * 1024,
    ) -> None:
        self._root = Path(root_dir).resolve()
        self._ignore_dirs = frozenset(ignore_dirs)
        self._text_exts = frozenset(ext.lower() for ext in text_extensions)
        self._max_content_bytes = max(1, max_content_bytes)
        self._files: dict[str, IndexedFile] = {}
        self._name_index: dict[str, set[str]] = defaultdict(set)
        self._content_index: dict[str, set[str]] = defaultdict(set)

    @property
    def file_count(self) -> int:
        """Return total number of currently indexed files."""
        return len(self._files)

    def build(self, *, index_content: bool = True) -> dict[str, int]:
        """Incrementally index files under root_dir and prune removed paths."""
        seen: set[str] = set()
        added = 0
        updated = 0
        unchanged = 0
        for dirpath, dirnames, filenames in os.walk(self._root):
            dirnames[:] = sorted(d for d in dirnames if d not in self._ignore_dirs)
            base = Path(dirpath)
            for fname in sorted(filenames):
                full_path = (base / fname).resolve()
                try:
                    stat = full_path.stat()
                except OSError:
                    continue
                rel = full_path.relative_to(self._root).as_posix()
                seen.add(rel)
                existing = self._files.get(rel)
                if existing and existing.mtime == stat.st_mtime and existing.size_bytes == stat.st_size:
                    unchanged += 1
                    continue
                if existing:
                    self._remove_from_indexes(rel)
                    updated += 1
                else:
                    added += 1
                line_count = self._index_file(full_path, rel, fname, stat.st_size, index_content)
                self._files[rel] = IndexedFile(
                    path=str(full_path),
                    rel_path=rel,
                    name=fname,
                    extension=full_path.suffix.lower(),
                    size_bytes=stat.st_size,
                    mtime=stat.st_mtime,
                    line_count=line_count,
                )
        removed = 0
        for rel in list(self._files):
            if rel not in seen:
                self._remove_from_indexes(rel)
                del self._files[rel]
                removed += 1
        return {"added": added, "updated": updated, "unchanged": unchanged, "removed": removed}

    def search(
        self,
        query: str,
        *,
        extensions: Sequence[str] | None = None,
        limit: int = 20,
    ) -> list[SearchResult]:
        """Query the index and return ranked search results."""
        terms = list(dict.fromkeys(tokenize(query)))
        if not terms:
            return []
        allowed_exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions} if extensions else None
        scores: dict[str, float] = defaultdict(float)
        matched: dict[str, set[str]] = defaultdict(set)
        for term in terms:
            for rel in self._name_index.get(term, ()):
                scores[rel] += 3.0
                matched[rel].add(term)
            for rel in self._content_index.get(term, ()):
                scores[rel] += 1.0
                matched[rel].add(term)
        results: list[SearchResult] = []
        raw_q = query.strip().lower()
        for rel, base_score in scores.items():
            entry = self._files[rel]
            if allowed_exts is not None and entry.extension not in allowed_exts:
                continue
            bonus = 2.0 if raw_q in entry.name.lower() else 0.0
            coverage = len(matched[rel]) / len(terms)
            results.append(
                SearchResult(
                    path=entry.path,
                    rel_path=entry.rel_path,
                    score=round((base_score + bonus) * (0.5 + coverage), 3),
                    extension=entry.extension,
                    size_bytes=entry.size_bytes,
                    matched_terms=tuple(sorted(matched[rel])),
                )
            )
        results.sort(key=lambda r: (-r.score, r.rel_path))
        return results[: max(1, limit)]

    def save(self, index_path: Path) -> Path:
        """Persist index metadata and inverted token maps to JSON."""
        index_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "root": str(self._root),
            "files": {rel: asdict(entry) for rel, entry in self._files.items()},
            "name_index": {k: sorted(v) for k, v in self._name_index.items()},
            "content_index": {k: sorted(v) for k, v in self._content_index.items()},
        }
        index_path.write_text(json.dumps(payload), encoding="utf-8")
        return index_path

    def load(self, index_path: Path) -> int:
        """Restore a persisted index from JSON."""
        data = json.loads(index_path.read_text(encoding="utf-8"))
        self._files = {rel: IndexedFile(**meta) for rel, meta in data.get("files", {}).items()}
        self._name_index = defaultdict(set, {k: set(v) for k, v in data.get("name_index", {}).items()})
        self._content_index = defaultdict(set, {k: set(v) for k, v in data.get("content_index", {}).items()})
        return len(self._files)

    def _index_file(
        self, full_path: Path, rel: str, name: str, size_bytes: int, index_content: bool
    ) -> int:
        for token in set(tokenize(rel)):
            self._name_index[token].add(rel)
        if not index_content or full_path.suffix.lower() not in self._text_exts:
            return 0
        if size_bytes > self._max_content_bytes:
            return 0
        try:
            text = full_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return 0
        for token in set(tokenize(text)):
            self._content_index[token].add(rel)
        return text.count("\n") + (1 if text else 0)

    def _remove_from_indexes(self, rel: str) -> None:
        for index in (self._name_index, self._content_index):
            empty_keys: list[str] = []
            for term, paths in index.items():
                paths.discard(rel)
                if not paths:
                    empty_keys.append(term)
            for key in empty_keys:
                del index[key]
