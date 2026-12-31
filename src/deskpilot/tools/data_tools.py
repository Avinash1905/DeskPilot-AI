"""Pure-stdlib JSON, YAML-subset, and CSV formatter/converter for DeskPilot-AI."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from enum import Enum
from typing import Any


class DataFormat(str, Enum):
    """Supported structured data formats."""

    JSON = "json"
    YAML = "yaml"
    CSV = "csv"


class DataError(ValueError):
    """Raised when structured data parsing or formatting fails."""


@dataclass(frozen=True)
class FormatResult:
    """Output returned by DataFormatter conversions."""

    source_format: DataFormat
    target_format: DataFormat
    content: str
    record_count: int


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if text == "" or text.lower() in ("null", "~", "none"):
        return None
    if text.lower() == "true":
        return True
    if text.lower() == "false":
        return False
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return [] if not inner else [_parse_scalar(part) for part in inner.split(",")]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _dump_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if any(ch in text for ch in (":", "#", "\n", "[", "]", "{", "}", ",")) or text.strip() != text:
        return json.dumps(text)
    if text.lower() in ("true", "false", "null", "none", "~"):
        return json.dumps(text)
    return text


def _parse_yaml_block(lines: list[tuple[int, str]], start: int, min_indent: int) -> tuple[Any, int]:
    idx = start
    if idx >= len(lines):
        return {}, idx
    is_list = lines[idx][1].startswith("- ") or lines[idx][1] == "-"
    if is_list:
        items: list[Any] = []
        while idx < len(lines) and lines[idx][0] == min_indent and lines[idx][1].startswith("-"):
            content = lines[idx][1][1:].strip()
            idx += 1
            if not content:
                if idx < len(lines) and lines[idx][0] > min_indent:
                    nested, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                    items.append(nested)
                else:
                    items.append(None)
            elif ":" in content and not content.startswith(('"', "'")):
                k, v = content.split(":", 1)
                entry: dict[str, Any] = {k.strip(): _parse_scalar(v) if v.strip() else None}
                if idx < len(lines) and lines[idx][0] > min_indent:
                    sub, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                    if isinstance(sub, dict):
                        entry.update(sub)
                items.append(entry)
            else:
                items.append(_parse_scalar(content))
        return items, idx
    mapping: dict[str, Any] = {}
    while idx < len(lines) and lines[idx][0] == min_indent:
        line = lines[idx][1]
        if ":" not in line:
            raise DataError(f"Expected key: value in YAML line: {line!r}")
        key, raw_val = line.split(":", 1)
        idx += 1
        if raw_val.strip():
            mapping[key.strip()] = _parse_scalar(raw_val)
        elif idx < len(lines) and lines[idx][0] > min_indent:
            nested, idx = _parse_yaml_block(lines, idx, lines[idx][0])
            mapping[key.strip()] = nested
        else:
            mapping[key.strip()] = None
    return mapping, idx


def _dump_yaml(value: Any, indent: int = 0) -> list[str]:
    pad = " " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for k, v in value.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:")
                lines.extend(_dump_yaml(v, indent + 2))
            elif isinstance(v, dict):
                lines.append(f"{pad}{k}: {{}}")
            elif isinstance(v, list):
                lines.append(f"{pad}{k}: []")
            else:
                lines.append(f"{pad}{k}: {_dump_scalar(v)}")
        return lines
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, (dict, list)) and item:
                sub = _dump_yaml(item, indent + 2)
                first = sub[0].lstrip()
                lines.append(f"{pad}- {first}")
                lines.extend(sub[1:])
            else:
                lines.append(f"{pad}- {_dump_scalar(item)}")
        return lines
    return [f"{pad}{_dump_scalar(value)}"]


class DataFormatter:
    """Parse, validate, pretty-print, and convert JSON, YAML, and CSV data."""

    def detect_format(self, text: str) -> DataFormat:
        """Heuristically detect JSON, YAML, or CSV format from content."""
        stripped = text.strip()
        if not stripped:
            raise DataError("Cannot detect format of empty input.")
        if stripped[0] in "{[":
            return DataFormat.JSON
        first_line = stripped.splitlines()[0]
        if ":" in first_line and "," not in first_line:
            return DataFormat.YAML
        if "," in first_line:
            return DataFormat.CSV
        return DataFormat.YAML

    def parse(self, text: str, fmt: DataFormat | None = None) -> tuple[Any, DataFormat]:
        """Parse text into Python objects using the explicit or detected format."""
        chosen = fmt or self.detect_format(text)
        if chosen == DataFormat.JSON:
            try:
                return json.loads(text), chosen
            except json.JSONDecodeError as exc:
                raise DataError(f"Invalid JSON: {exc}") from exc
        if chosen == DataFormat.YAML:
            prepared: list[tuple[int, str]] = []
            for raw_line in text.splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#") or stripped == "---":
                    continue
                indent = len(raw_line) - len(raw_line.lstrip(" "))
                prepared.append((indent, stripped))
            if not prepared:
                return {}, chosen
            data, _ = _parse_yaml_block(prepared, 0, prepared[0][0])
            return data, chosen
        if chosen == DataFormat.CSV:
            reader = csv.DictReader(io.StringIO(text.strip()))
            if not reader.fieldnames:
                raise DataError("CSV input is missing header row.")
            return [dict(row) for row in reader], chosen
        raise DataError(f"Unsupported format: {chosen}")

    def dump(
        self,
        data: Any,
        fmt: DataFormat,
        *,
        indent: int = 2,
        sort_keys: bool = False,
        compact: bool = False,
    ) -> str:
        """Serialize Python objects to JSON, YAML, or CSV."""
        if fmt == DataFormat.JSON:
            if compact:
                return json.dumps(data, sort_keys=sort_keys, separators=(",", ":"))
            return json.dumps(data, indent=indent, sort_keys=sort_keys) + "\n"
        if fmt == DataFormat.YAML:
            payload = self._sort_recursive(data) if sort_keys else data
            return "\n".join(_dump_yaml(payload)) + "\n"
        if fmt == DataFormat.CSV:
            if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
                raise DataError("CSV output requires a list of objects (dicts).")
            if not data:
                return ""
            fieldnames: list[str] = []
            for row in data:
                for key in row:
                    if key not in fieldnames:
                        fieldnames.append(key)
            if sort_keys:
                fieldnames.sort()
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(data)
            return buf.getvalue()
        raise DataError(f"Unsupported output format: {fmt}")

    def convert(
        self,
        text: str,
        target_format: DataFormat,
        *,
        source_format: DataFormat | None = None,
        indent: int = 2,
        sort_keys: bool = False,
        compact: bool = False,
    ) -> FormatResult:
        """Parse and re-serialize structured data between formats."""
        data, src = self.parse(text, source_format)
        rendered = self.dump(data, target_format, indent=indent, sort_keys=sort_keys, compact=compact)
        count = len(data) if isinstance(data, (list, dict)) else 1
        return FormatResult(
            source_format=src,
            target_format=target_format,
            content=rendered,
            record_count=count,
        )

    @classmethod
    def _sort_recursive(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: cls._sort_recursive(value[k]) for k in sorted(value)}
        if isinstance(value, list):
            return [cls._sort_recursive(item) for item in value]
        return value
