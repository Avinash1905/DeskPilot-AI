"""Command parser protocol, tokenization, and base parser implementation."""

from __future__ import annotations

import re
import shlex
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from deskpilot.core.exceptions import CommandParseError
from deskpilot.core.models import Command

_SPACE_COLLAPSE = re.compile(r"\s+")
_FLAG_PATTERN = re.compile(r"^--([a-zA-Z0-9][a-zA-Z0-9_-]*)(?:=(.*))?$")
_SHORT_FLAG_PATTERN = re.compile(r"^-([a-zA-Z])$")


@dataclass(frozen=True, slots=True)
class ParseContext:
    """Contextual state supplied to command parsers."""

    source: str = "cli"
    cwd: str | None = None
    active_window: str | None = None
    variables: dict[str, Any] = field(default_factory=dict)
    locale: str = "en"


@dataclass(frozen=True, slots=True)
class TokenizedInput:
    """Structured breakdown of raw command text into tokens and flags."""

    raw: str
    normalized: str
    tokens: tuple[str, ...]
    positional: tuple[str, ...]
    flags: dict[str, str | bool]

    @property
    def head(self) -> str:
        """Return the first positional token in lowercase, or empty string."""
        return self.positional[0].lower() if self.positional else ""


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Result returned by a command parser attempt."""

    command: Command | None = None
    parser_name: str = ""
    warnings: tuple[str, ...] = ()
    error: str | None = None

    @property
    def matched(self) -> bool:
        """Return True if parsing produced a Command."""
        return self.command is not None

    @classmethod
    def failure(cls, message: str, *, parser_name: str = "") -> ParseResult:
        """Construct an unmatched ParseResult with an error message."""
        return cls(command=None, parser_name=parser_name, error=message)


def normalize_text(raw: str) -> str:
    """Trim and collapse consecutive whitespace while preserving case."""
    return _SPACE_COLLAPSE.sub(" ", raw.strip())


def tokenize_command(raw: str) -> TokenizedInput:
    """Split a command string into positional arguments and CLI-style flags."""
    normalized = normalize_text(raw)
    if not normalized:
        return TokenizedInput(raw=raw, normalized="", tokens=(), positional=(), flags={})

    try:
        tokens = tuple(shlex.split(normalized, posix=True))
    except ValueError:
        # Gracefully fall back to whitespace splitting on unmatched quotes
        tokens = tuple(normalized.split(" "))

    positional: list[str] = []
    flags: dict[str, str | bool] = {}
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            positional.extend(tokens[idx + 1 :])
            break
        long_match = _FLAG_PATTERN.match(tok)
        if long_match:
            key = long_match.group(1).replace("-", "_")
            inline_val = long_match.group(2)
            if inline_val is not None:
                flags[key] = inline_val
            elif idx + 1 < len(tokens) and not tokens[idx + 1].startswith("-"):
                flags[key] = tokens[idx + 1]
                idx += 1
            else:
                flags[key] = True
            idx += 1
            continue
        short_match = _SHORT_FLAG_PATTERN.match(tok)
        if short_match:
            key = short_match.group(1)
            flags[key] = True
            idx += 1
            continue
        positional.append(tok)
        idx += 1

    return TokenizedInput(
        raw=raw,
        normalized=normalized,
        tokens=tokens,
        positional=tuple(positional),
        flags=flags,
    )


@runtime_checkable
class CommandParser(Protocol):
    """Protocol implemented by all DeskPilot command parsers."""

    name: str

    def can_parse(self, raw_text: str, context: ParseContext | None = None) -> bool:
        """Return True if this parser is willing to handle raw_text."""
        ...

    def parse(self, raw_text: str, context: ParseContext | None = None) -> ParseResult:
        """Attempt to parse raw_text into a structured Command."""
        ...


class BaseCommandParser(ABC):
    """Abstract base parser providing input validation and tokenization."""

    name: str = "base"

    def preprocess(self, raw_text: str) -> TokenizedInput:
        """Normalize and tokenize raw command text."""
        if not raw_text or not raw_text.strip():
            raise CommandParseError("Command text cannot be empty")
        return tokenize_command(raw_text)

    def can_parse(self, raw_text: str, context: ParseContext | None = None) -> bool:
        return bool(raw_text and raw_text.strip())

    def parse(self, raw_text: str, context: ParseContext | None = None) -> ParseResult:
        ctx = context or ParseContext()
        try:
            tokenized = self.preprocess(raw_text)
        except CommandParseError as exc:
            return ParseResult.failure(exc.message, parser_name=self.name)
        return self._parse_tokens(tokenized, ctx)

    @abstractmethod
    def _parse_tokens(self, tokenized: TokenizedInput, context: ParseContext) -> ParseResult:
        """Parse tokenized input into a ParseResult."""


class CompositeCommandParser:
    """Runs multiple parsers in priority order and returns the highest-confidence match."""

    def __init__(self, parsers: Sequence[CommandParser] = (), *, name: str = "composite") -> None:
        self.name = name
        self._parsers: list[CommandParser] = list(parsers)

    def add_parser(self, parser: CommandParser) -> None:
        """Register an additional parser."""
        self._parsers.append(parser)

    def can_parse(self, raw_text: str, context: ParseContext | None = None) -> bool:
        return any(p.can_parse(raw_text, context) for p in self._parsers)

    def parse(self, raw_text: str, context: ParseContext | None = None) -> ParseResult:
        ctx = context or ParseContext()
        best: ParseResult | None = None
        errors: list[str] = []
        for parser in self._parsers:
            if not parser.can_parse(raw_text, ctx):
                continue
            result = parser.parse(raw_text, ctx)
            if result.matched and result.command is not None:
                if best is None or (
                    best.command is not None and result.command.confidence > best.command.confidence
                ):
                    best = result
                    if result.command.confidence >= 0.99:
                        return best
            elif result.error:
                errors.append(f"{parser.name}: {result.error}")
        if best is not None:
            return best
        message = "; ".join(errors) if errors else f"No parser matched command: {raw_text!r}"
        return ParseResult.failure(message, parser_name=self.name)
