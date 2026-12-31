"""Path safety, shell quoting, formatting, and validation helpers."""

from __future__ import annotations

import os
import re
import shlex
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from deskpilot.core.exceptions import SandboxViolationError, ValidationError

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE_RUN = re.compile(r"\s+")
_WINDOWS_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")


def resolve_sandbox_path(
    raw_path: str | Path,
    sandbox_root: str | Path,
    *,
    allow_symlinks: bool = False,
) -> Path:
    """Resolve a path and enforce that it remains strictly inside sandbox_root."""
    root = Path(sandbox_root).expanduser().resolve(strict=False)
    candidate_input = Path(raw_path).expanduser()
    joined = candidate_input if candidate_input.is_absolute() else root / candidate_input

    if not allow_symlinks:
        probe = joined
        while probe != root and probe != probe.parent:
            if probe.is_symlink():
                raise SandboxViolationError(
                    f"Symlinks are disallowed inside sandbox: {raw_path}",
                    context={"path": str(raw_path), "symlink": str(probe)},
                )
            probe = probe.parent

    resolved = joined.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise SandboxViolationError(
            f"Path escapes sandbox root: {raw_path}",
            context={"path": str(raw_path), "sandbox_root": str(root)},
        ) from exc
    return resolved


def is_subpath(candidate: str | Path, parent: str | Path) -> bool:
    """Return True if candidate resolves inside parent."""
    try:
        Path(candidate).resolve(strict=False).relative_to(Path(parent).resolve(strict=False))
        return True
    except ValueError:
        return False


def quote_arg(arg: str, *, platform: str | None = None) -> str:
    """Quote a single CLI argument safely for POSIX or Windows shells."""
    target = (platform or os.name).lower()
    if target in {"nt", "win32", "windows"}:
        if not arg:
            return '""'
        if not any(ch in arg for ch in ' \t\n\v"'):
            return arg
        escaped = arg.replace('"', '\\"')
        return f'"{escaped}"'
    return shlex.quote(arg)


def format_command(parts: Iterable[str], *, platform: str | None = None) -> str:
    """Format a sequence of command tokens into a safely quoted command line."""
    return " ".join(quote_arg(str(part), platform=platform) for part in parts)


def sanitize_filename(name: str, *, replacement: str = "_", max_length: int = 120) -> str:
    """Sanitize a string into a safe cross-platform filename component."""
    normalized = unicodedata.normalize("NFKC", name).strip()
    cleaned = _INVALID_FILENAME_CHARS.sub(replacement, normalized)
    cleaned = _WHITESPACE_RUN.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "untitled"
    stem, ext = os.path.splitext(cleaned)
    if stem.upper() in _WINDOWS_RESERVED:
        stem = f"{stem}_file"
    allowed_stem = max(1, max_length - len(ext))
    result = f"{stem[:allowed_stem].rstrip(' .')}{ext}"
    return result or "untitled"


def slugify(text: str, *, max_length: int = 64) -> str:
    """Convert arbitrary text into a lowercase ASCII URL/ID-safe slug."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug[:max_length].rstrip("-") or "item"


def format_bytes(size_bytes: int) -> str:
    """Format a byte count into a human-readable string (e.g. '1.5 MB')."""
    if size_bytes < 0:
        raise ValidationError(f"size_bytes cannot be negative: {size_bytes}")
    value = float(size_bytes)
    for unit in _SIZE_UNITS:
        if value < 1024.0 or unit == _SIZE_UNITS[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} PB"


def truncate_text(text: str, max_length: int = 80, *, ellipsis: str = "...") -> str:
    """Truncate text to at most max_length characters preserving readability."""
    if max_length < 0:
        raise ValidationError("max_length cannot be negative")
    if len(text) <= max_length:
        return text
    if max_length <= len(ellipsis):
        return ellipsis[:max_length]
    return f"{text[: max_length - len(ellipsis)]}{ellipsis}"


def require_non_empty(value: str | None, field_name: str) -> str:
    """Validate that a string is non-empty after stripping whitespace."""
    if value is None or not value.strip():
        raise ValidationError(f"'{field_name}' must be a non-empty string", context={"field": field_name})
    return value.strip()


def require_in_range(
    value: int | float,
    field_name: str,
    *,
    minimum: int | float | None = None,
    maximum: int | float | None = None,
) -> int | float:
    """Validate that a numeric value falls within optional inclusive bounds."""
    if isinstance(value, bool):
        raise ValidationError(f"'{field_name}' must be numeric, not bool")
    if minimum is not None and value < minimum:
        raise ValidationError(f"'{field_name}' must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValidationError(f"'{field_name}' must be <= {maximum}, got {value}")
    return value


def ensure_mapping_keys(
    mapping: dict[str, Any],
    required_keys: Iterable[str],
    *,
    label: str = "payload",
) -> None:
    """Ensure all required keys are present in a mapping."""
    missing = [key for key in required_keys if key not in mapping]
    if missing:
        raise ValidationError(
            f"Missing required keys in {label}: {', '.join(missing)}",
            context={"missing_keys": missing, "label": label},
        )


def chunked(items: Iterable[Any], size: int) -> list[list[Any]]:
    """Split an iterable into lists of at most `size` elements."""
    if size <= 0:
        raise ValidationError("chunk size must be positive")
    buffer: list[Any] = []
    groups: list[list[Any]] = []
    for item in items:
        buffer.append(item)
        if len(buffer) == size:
            groups.append(buffer)
            buffer = []
    if buffer:
        groups.append(buffer)
    return groups
