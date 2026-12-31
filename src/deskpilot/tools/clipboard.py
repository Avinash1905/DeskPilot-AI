"""Clipboard history buffer and deterministic text transform tool."""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from deskpilot.core.cache import hash_text
from deskpilot.core.exceptions import ToolExecutionError
from deskpilot.core.models import StepRisk
from deskpilot.core.utils import slugify
from deskpilot.tools.base import BaseTool, ToolActionSchema, ToolContext, ToolParamSchema, ToolSchema

TransformFn = Callable[[str], str]


def _collapse_spaces(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text).strip()


def _pretty_json(text: str) -> str:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolExecutionError(f"Clipboard content is not valid JSON: {exc}") from exc
    return json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=False)


def _minify_json(text: str) -> str:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolExecutionError(f"Clipboard content is not valid JSON: {exc}") from exc
    return json.dumps(parsed, separators=(",", ":"), ensure_ascii=False)


def _sort_lines(text: str) -> str:
    return "\n".join(sorted(text.splitlines()))


def _dedupe_lines(text: str) -> str:
    seen: set[str] = set()
    unique: list[str] = []
    for line in text.splitlines():
        if line not in seen:
            seen.add(line)
            unique.append(line)
    return "\n".join(unique)


TRANSFORMS: dict[str, TransformFn] = {
    "trim": str.strip,
    "upper": str.upper,
    "lower": str.lower,
    "title": str.title,
    "slug": slugify,
    "collapse_spaces": _collapse_spaces,
    "pretty_json": _pretty_json,
    "minify_json": _minify_json,
    "sort_lines": _sort_lines,
    "dedupe_lines": _dedupe_lines,
    "single_line": lambda s: " ".join(part.strip() for part in s.splitlines() if part.strip()),
}

CLIPBOARD_TOOL_SCHEMA = ToolSchema(
    name="clipboard",
    version="1.0.0",
    description="Manage clipboard history and apply text transformations.",
    actions=(
        ToolActionSchema(
            name="get",
            description="Return the current clipboard text.",
            risk=StepRisk.SAFE,
        ),
        ToolActionSchema(
            name="set",
            description="Set the current clipboard text and append to history.",
            risk=StepRisk.LOW,
            reversible=True,
            params=(
                ToolParamSchema("text", "string", required=True),
                ToolParamSchema("pinned", "bool", default=False),
            ),
        ),
        ToolActionSchema(
            name="history",
            description="List or search recent clipboard entries.",
            risk=StepRisk.SAFE,
            params=(
                ToolParamSchema("limit", "int", default=10),
                ToolParamSchema("query", "string", default=""),
            ),
        ),
        ToolActionSchema(
            name="transform",
            description="Apply a named text transform to the current clipboard.",
            risk=StepRisk.LOW,
            reversible=True,
            params=(
                ToolParamSchema("transform", "string", required=True, choices=tuple(sorted(TRANSFORMS))),
            ),
        ),
        ToolActionSchema(
            name="clear",
            description="Clear unpinned clipboard history.",
            risk=StepRisk.MODERATE,
            params=(ToolParamSchema("include_pinned", "bool", default=False),),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class ClipboardEntry:
    """Single snapshot stored in clipboard history."""

    text: str
    content_hash: str
    pinned: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "content_hash": self.content_hash,
            "pinned": self.pinned,
            "length": len(self.text),
            "created_at": self.created_at,
        }


class ClipboardManager:
    """Bounded clipboard history buffer with deduplication and pinning."""

    def __init__(self, *, max_entries: int = 100) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self.max_entries = max_entries
        self._entries: deque[ClipboardEntry] = deque(maxlen=max_entries)

    def get(self) -> str:
        """Return the active clipboard text or an empty string if empty."""
        return self._entries[-1].text if self._entries else ""

    def set(self, text: str, *, pinned: bool = False) -> ClipboardEntry:
        """Store new clipboard text, moving duplicate entries to the top."""
        digest = hash_text(text)
        preserved_pin = pinned
        for existing in list(self._entries):
            if existing.content_hash == digest:
                preserved_pin = preserved_pin or existing.pinned
                self._entries.remove(existing)
                break
        entry = ClipboardEntry(text=text, content_hash=digest, pinned=preserved_pin)
        self._entries.append(entry)
        return entry

    def history(self, *, limit: int = 10, query: str = "") -> list[ClipboardEntry]:
        """Return recent clipboard entries newest-first, optionally filtered."""
        needle = query.strip().lower()
        items: list[ClipboardEntry] = []
        for entry in reversed(self._entries):
            if needle and needle not in entry.text.lower():
                continue
            items.append(entry)
            if len(items) >= limit:
                break
        return items

    def transform(self, name: str) -> tuple[str, str]:
        """Transform current clipboard text and return `(previous, updated)`."""
        fn = TRANSFORMS.get(name)
        if fn is None:
            raise ToolExecutionError(f"Unknown clipboard transform: {name!r}")
        previous = self.get()
        updated = fn(previous)
        self.set(updated)
        return previous, updated

    def clear(self, *, include_pinned: bool = False) -> int:
        """Clear clipboard history entries and return count removed."""
        before = len(self._entries)
        if include_pinned:
            self._entries.clear()
        else:
            pinned = [entry for entry in self._entries if entry.pinned]
            self._entries.clear()
            self._entries.extend(pinned)
        return before - len(self._entries)


class ClipboardTool(BaseTool):
    """Tool wrapper exposing ClipboardManager operations."""

    def __init__(self, manager: ClipboardManager | None = None) -> None:
        super().__init__(CLIPBOARD_TOOL_SCHEMA)
        self.manager = manager or ClipboardManager()

    def _dispatch(
        self,
        action: str,
        params: dict[str, Any],
        context: ToolContext,
    ) -> tuple[Any, dict[str, Any] | None]:
        if action == "get":
            text = self.manager.get()
            return {"text": text, "length": len(text)}, None

        if action == "set":
            previous = self.manager.get()
            text: str = params["text"]
            if not context.dry_run:
                entry = self.manager.set(text, pinned=params["pinned"])
                data = entry.to_dict()
            else:
                data = {"text": text, "pinned": params["pinned"], "length": len(text)}
            return data, {"action": "set", "text": previous}

        if action == "history":
            entries = self.manager.history(limit=params["limit"], query=params["query"])
            return {"count": len(entries), "entries": [e.to_dict() for e in entries]}, None

        if action == "transform":
            previous = self.manager.get()
            fn = TRANSFORMS[params["transform"]]
            updated = fn(previous)
            if not context.dry_run:
                self.manager.set(updated)
            return {
                "transform": params["transform"],
                "previous": previous,
                "text": updated,
            }, {"action": "set", "text": previous}

        if action == "clear":
            removed = 0 if context.dry_run else self.manager.clear(include_pinned=params["include_pinned"])
            return {"removed": removed}, None

        raise ToolExecutionError(f"Unsupported clipboard action: {action}")
