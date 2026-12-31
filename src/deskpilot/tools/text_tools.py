"""Text transformation, regex replace, and stats utilities for DeskPilot-AI."""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass
from enum import Enum


class CaseStyle(str, Enum):
    """Supported text casing styles."""

    LOWER = "lower"
    UPPER = "upper"
    TITLE = "title"
    SENTENCE = "sentence"
    SNAKE = "snake"
    KEBAB = "kebab"
    CAMEL = "camel"
    PASCAL = "pascal"


@dataclass(frozen=True)
class RegexMatch:
    """Single regex match span with line metadata."""

    match: str
    start: int
    end: int
    line: int
    groups: tuple[str, ...]


@dataclass(frozen=True)
class ReplaceResult:
    """Outcome of a regex substitution operation."""

    text: str
    replacements: int
    dry_run: bool
    matches: tuple[RegexMatch, ...]


@dataclass(frozen=True)
class TextStats:
    """Quantitative summary of a text buffer."""

    characters: int
    characters_no_ws: int
    words: int
    lines: int
    non_empty_lines: int


def _split_words(text: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^a-zA-Z0-9]+", spaced) if w]


class TextTransformer:
    """Pure stdlib text transformation and regex toolkit."""

    def convert_case(self, text: str, style: CaseStyle) -> str:
        """Convert text into the requested case convention."""
        if style == CaseStyle.LOWER:
            return text.lower()
        if style == CaseStyle.UPPER:
            return text.upper()
        if style == CaseStyle.TITLE:
            return text.title()
        if style == CaseStyle.SENTENCE:
            stripped = text.strip()
            return stripped[0].upper() + stripped[1:].lower() if stripped else ""
        words = [w.lower() for w in _split_words(text)]
        if style == CaseStyle.SNAKE:
            return "_".join(words)
        if style == CaseStyle.KEBAB:
            return "-".join(words)
        if style == CaseStyle.PASCAL:
            return "".join(w.capitalize() for w in words)
        if style == CaseStyle.CAMEL:
            return "" if not words else words[0] + "".join(w.capitalize() for w in words[1:])
        raise ValueError(f"Unsupported case style: {style}")

    def normalize_whitespace(
        self,
        text: str,
        *,
        collapse_spaces: bool = True,
        strip_lines: bool = True,
        collapse_blank_lines: bool = True,
    ) -> str:
        """Clean redundant spaces, trailing whitespace, and repeated blank lines."""
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        cleaned: list[str] = []
        blank_streak = 0
        for line in lines:
            item = line
            if collapse_spaces:
                item = re.sub(r"[ \t]+", " ", item)
            if strip_lines:
                item = item.strip()
            if item == "":
                blank_streak += 1
                if collapse_blank_lines and blank_streak > 1:
                    continue
            else:
                blank_streak = 0
            cleaned.append(item)
        return "\n".join(cleaned).strip()

    def regex_find(
        self,
        text: str,
        pattern: str,
        *,
        ignore_case: bool = False,
        multiline: bool = False,
    ) -> list[RegexMatch]:
        """Locate all regex matches with 1-based line numbers."""
        compiled = self._compile(pattern, ignore_case=ignore_case, multiline=multiline)
        results: list[RegexMatch] = []
        for match in compiled.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            results.append(
                RegexMatch(
                    match=match.group(0),
                    start=match.start(),
                    end=match.end(),
                    line=line_no,
                    groups=tuple("" if g is None else g for g in match.groups()),
                )
            )
        return results

    def regex_replace(
        self,
        text: str,
        pattern: str,
        replacement: str,
        *,
        count: int = 0,
        ignore_case: bool = False,
        multiline: bool = False,
        dry_run: bool = False,
    ) -> ReplaceResult:
        """Run regex substitution with match metadata and optional dry-run mode."""
        compiled = self._compile(pattern, ignore_case=ignore_case, multiline=multiline)
        matches = self.regex_find(text, pattern, ignore_case=ignore_case, multiline=multiline)
        if count > 0:
            matches = matches[:count]
        if dry_run:
            return ReplaceResult(
                text=text,
                replacements=len(matches),
                dry_run=True,
                matches=tuple(matches),
            )
        updated, total = compiled.subn(replacement, text, count=count)
        return ReplaceResult(
            text=updated,
            replacements=total,
            dry_run=False,
            matches=tuple(matches),
        )

    def deduplicate_lines(self, text: str, *, ignore_case: bool = False) -> str:
        """Remove duplicate lines while preserving first-seen order."""
        seen: set[str] = set()
        output: list[str] = []
        for line in text.splitlines():
            key = line.lower() if ignore_case else line
            if key not in seen:
                seen.add(key)
                output.append(line)
        return "\n".join(output)

    def sort_lines(
        self,
        text: str,
        *,
        reverse: bool = False,
        ignore_case: bool = True,
        unique: bool = False,
    ) -> str:
        """Sort lines with optional deduplication."""
        lines = text.splitlines()
        if unique:
            lines = self.deduplicate_lines(text, ignore_case=ignore_case).splitlines()
        key_fn = (lambda s: s.lower()) if ignore_case else None
        return "\n".join(sorted(lines, key=key_fn, reverse=reverse))

    def wrap(self, text: str, width: int = 80) -> str:
        """Word-wrap each paragraph to a maximum line width."""
        if width < 10:
            raise ValueError("Wrap width must be at least 10 characters.")
        paragraphs = text.split("\n\n")
        wrapped = [textwrap.fill(" ".join(p.split()), width=width) for p in paragraphs]
        return "\n\n".join(wrapped)

    def truncate(self, text: str, max_chars: int, *, suffix: str = "...") -> str:
        """Truncate text cleanly without exceeding max_chars."""
        if max_chars < len(suffix):
            raise ValueError("max_chars must be >= len(suffix).")
        if len(text) <= max_chars:
            return text
        return text[: max_chars - len(suffix)].rstrip() + suffix

    def stats(self, text: str) -> TextStats:
        """Compute character, word, and line counts."""
        lines = text.splitlines()
        return TextStats(
            characters=len(text),
            characters_no_ws=sum(1 for ch in text if not ch.isspace()),
            words=len(text.split()),
            lines=len(lines),
            non_empty_lines=sum(1 for line in lines if line.strip()),
        )

    @staticmethod
    def _compile(pattern: str, *, ignore_case: bool, multiline: bool) -> re.Pattern[str]:
        flags = 0
        if ignore_case:
            flags |= re.IGNORECASE
        if multiline:
            flags |= re.MULTILINE
        try:
            return re.compile(pattern, flags)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern {pattern!r}: {exc}") from exc
