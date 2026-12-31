"""Typed slot definitions and natural-language argument extraction."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from deskpilot.core.exceptions import SlotExtractionError

_QUOTED_RE = re.compile(r'"([^"]+)"|\'([^\']+)\'')
_KV_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_-]*)=(\"[^\"]+\"|'[^']+'|\S+)")
_EXT_RE = re.compile(r"(?:\*|\s|^)(\.[a-zA-Z0-9]{1,8})\b")
_SIZE_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(b|kb|mb|gb|tb)\b", re.I)
_NUMBER_RE = re.compile(r"\b(-?\d+(?:\.\d+)?)\b")
_PATH_TOKEN_RE = re.compile(r"(?:[A-Za-z]:\\[^\s\"']+|~/[^\s\"']+|\.{1,2}/[^\s\"']+|/[^\s\"']+)")
_MOVE_TO_RE = re.compile(r"\b(?:to|into|as)\s+(\"[^\"]+\"|'[^']+'|\S+)", re.I)
_FROM_RE = re.compile(r"\b(?:from|in)\s+(\"[^\"]+\"|'[^']+'|\S+)", re.I)

_UNIT_MULTIPLIERS = {
    "b": 1,
    "kb": 1024,
    "mb": 1024**2,
    "gb": 1024**3,
    "tb": 1024**4,
}


class SlotType(str, Enum):
    """Supported scalar slot types for automatic coercion."""

    STRING = "string"
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    PATH = "path"
    LIST = "list"


@dataclass(frozen=True, slots=True)
class SlotSpec:
    """Schema specification for an expected command slot."""

    name: str
    slot_type: SlotType = SlotType.STRING
    required: bool = False
    default: Any = None
    choices: tuple[str, ...] = ()
    description: str = ""
    pattern: re.Pattern[str] | None = None
    extractor: Callable[[str], Any] | None = None


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """Extracted and validated slot values with diagnostic info."""

    values: dict[str, Any] = field(default_factory=dict)
    missing_required: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def is_valid(self) -> bool:
        """Return True if all required slots are present without errors."""
        return not self.missing_required and not self.errors


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def coerce_slot_value(value: Any, slot_type: SlotType, name: str) -> Any:
    """Coerce a raw extracted value to the requested SlotType."""
    if slot_type == SlotType.STRING or slot_type == SlotType.PATH:
        return _strip_quotes(str(value).strip())
    if slot_type == SlotType.INT:
        try:
            return int(float(str(value).strip()))
        except ValueError as exc:
            raise SlotExtractionError(f"Slot '{name}' expects int, got {value!r}") from exc
    if slot_type == SlotType.FLOAT:
        try:
            return float(str(value).strip())
        except ValueError as exc:
            raise SlotExtractionError(f"Slot '{name}' expects float, got {value!r}") from exc
    if slot_type == SlotType.BOOL:
        if isinstance(value, bool):
            return value
        normalized = str(value).strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
        raise SlotExtractionError(f"Slot '{name}' expects bool, got {value!r}")
    if slot_type == SlotType.LIST:
        if isinstance(value, (list, tuple)):
            return [_strip_quotes(str(v).strip()) for v in value]
        return [item.strip() for item in str(value).split(",") if item.strip()]
    return value


def extract_key_values(text: str) -> dict[str, str]:
    """Extract key=value pairs from raw text."""
    return {m.group(1).replace("-", "_"): _strip_quotes(m.group(2)) for m in _KV_RE.finditer(text)}


def extract_quoted_strings(text: str) -> list[str]:
    """Extract single- or double-quoted strings in order of appearance."""
    return [m.group(1) if m.group(1) is not None else m.group(2) for m in _QUOTED_RE.finditer(text)]


def extract_extensions(text: str) -> list[str]:
    """Extract lowercase file extensions (e.g. '.pdf', '.png')."""
    seen: list[str] = []
    for match in _EXT_RE.finditer(text):
        ext = match.group(1).lower()
        if ext not in seen:
            seen.append(ext)
    return seen


def extract_size_bytes(text: str) -> int | None:
    """Extract a file size expression such as '10 MB' as integer bytes."""
    match = _SIZE_RE.search(text)
    if not match:
        return None
    magnitude = float(match.group(1))
    unit = match.group(2).lower()
    return int(magnitude * _UNIT_MULTIPLIERS[unit])


def extract_paths(text: str) -> list[str]:
    """Extract likely filesystem path literals from free text."""
    return [m.group(0) for m in _PATH_TOKEN_RE.finditer(text)]


def extract_preposition_target(text: str, *, mode: str = "to") -> str | None:
    """Extract the target following 'to/into/as' or 'from/in'."""
    pattern = _MOVE_TO_RE if mode == "to" else _FROM_RE
    match = pattern.search(text)
    return _strip_quotes(match.group(1)) if match else None


class SlotExtractor:
    """Extracts, coerces, and validates typed slots against SlotSpecs."""

    def extract(
        self,
        text: str,
        specs: Sequence[SlotSpec],
        *,
        overrides: Mapping[str, Any] | None = None,
        strict: bool = False,
    ) -> ExtractionResult:
        """Extract all specified slots from raw command text."""
        kv_pairs = extract_key_values(text)
        values: dict[str, Any] = {}
        missing: list[str] = []
        errors: dict[str, str] = {}

        for spec in specs:
            raw: Any = None
            has_value = False

            if overrides and spec.name in overrides:
                raw = overrides[spec.name]
                has_value = True
            elif spec.name in kv_pairs:
                raw = kv_pairs[spec.name]
                has_value = True
            elif spec.extractor is not None:
                extracted = spec.extractor(text)
                if extracted is not None:
                    raw = extracted
                    has_value = True
            elif spec.pattern is not None:
                match = spec.pattern.search(text)
                if match:
                    raw = match.group(1) if match.groups() else match.group(0)
                    has_value = True
            elif spec.slot_type == SlotType.INT or spec.slot_type == SlotType.FLOAT:
                num_match = _NUMBER_RE.search(text)
                if num_match:
                    raw = num_match.group(1)
                    has_value = True

            if not has_value:
                if spec.default is not None:
                    values[spec.name] = spec.default
                elif spec.required:
                    missing.append(spec.name)
                continue

            try:
                coerced = coerce_slot_value(raw, spec.slot_type, spec.name)
                if spec.choices and str(coerced) not in spec.choices:
                    raise SlotExtractionError(
                        f"Slot '{spec.name}' value {coerced!r} not in allowed choices {spec.choices}"
                    )
                values[spec.name] = coerced
            except SlotExtractionError as exc:
                errors[spec.name] = exc.message

        result = ExtractionResult(
            values=values,
            missing_required=tuple(missing),
            errors=errors,
        )
        if strict and not result.is_valid:
            raise SlotExtractionError(
                "Slot extraction failed validation",
                context={
                    "missing_required": list(result.missing_required),
                    "errors": dict(result.errors),
                },
            )
        return result
