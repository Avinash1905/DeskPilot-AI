"""Filesystem path-jail and directory traversal protection for DeskPilot."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from deskpilot.safety.base import (
    ActionRequest,
    PermissionEffect,
    PolicyDecision,
    RiskLevel,
    SafetyError,
    SafetyGuard,
)

_WINDOWS_RESERVED = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f]")


class PathViolationError(SafetyError):
    """Raised when a filesystem path escapes an allowed root or fails hygiene checks."""


@dataclass(frozen=True, slots=True)
class JailConfig:
    """Configuration controlling allowed roots, symlinks, and blocked patterns."""

    allowed_roots: tuple[Path, ...]
    follow_symlinks: bool = False
    allow_hidden: bool = False
    denied_extensions: frozenset[str] = field(default_factory=frozenset)
    denied_names: frozenset[str] = field(default_factory=lambda: frozenset({".git", ".ssh", ".env"}))


class PathJail(SafetyGuard):
    """Validates and resolves file paths strictly inside configured root directories."""

    def __init__(self, config: JailConfig) -> None:
        if not config.allowed_roots:
            raise ValueError("PathJail requires at least one allowed root directory")
        self._config = config
        self._roots = tuple(root.expanduser().resolve() for root in config.allowed_roots)

    @property
    def roots(self) -> tuple[Path, ...]:
        """Return the canonical allowed root directories."""
        return self._roots

    def resolve_safe(self, raw_path: str | Path) -> Path:
        """Validate ``raw_path`` and return its canonical absolute ``Path`` inside the jail."""
        text = str(raw_path)
        if not text.strip():
            raise PathViolationError("Empty path is not allowed")
        if _CONTROL_CHAR_RE.search(text):
            raise PathViolationError(f"Path contains illegal control characters: {text!r}")

        candidate = Path(text).expanduser()
        raw_parts = candidate.parts
        for part in raw_parts:
            if part == "..":
                raise PathViolationError(f"Path traversal segment '..' rejected in '{text}'")
            stem = part.split(".", 1)[0].upper()
            if stem in _WINDOWS_RESERVED:
                raise PathViolationError(f"Reserved device name '{part}' rejected in '{text}'")
            if part in self._config.denied_names:
                raise PathViolationError(f"Protected path segment '{part}' is denied")
            if not self._config.allow_hidden and part.startswith(".") and part not in {".", ".."}:
                raise PathViolationError(f"Hidden path segment '{part}' is not permitted")

        base = candidate if candidate.is_absolute() else (self._roots[0] / candidate)
        resolved = base.resolve(strict=False)

        if not self._config.follow_symlinks and base.is_symlink():
            raise PathViolationError(f"Symlink target access denied for '{text}'")

        if not self._is_within_roots(resolved):
            raise PathViolationError(f"Path '{resolved}' escapes allowed jail roots")

        for part in resolved.parts:
            if part in self._config.denied_names:
                raise PathViolationError(f"Resolved path enters protected segment '{part}'")

        if self._config.denied_extensions and resolved.suffix.lower() in {
            ext.lower() for ext in self._config.denied_extensions
        }:
            raise PathViolationError(f"File extension '{resolved.suffix}' is blocked by policy")

        return resolved

    def is_allowed(self, raw_path: str | Path) -> bool:
        """Return True if ``raw_path`` passes all jail checks without raising."""
        try:
            self.resolve_safe(raw_path)
            return True
        except PathViolationError:
            return False

    def relative_to_root(self, raw_path: str | Path) -> tuple[Path, Path]:
        """Return ``(root, relative_path)`` for a validated path inside the jail."""
        resolved = self.resolve_safe(raw_path)
        for root in self._roots:
            try:
                return root, resolved.relative_to(root)
            except ValueError:
                continue
        raise PathViolationError(f"Path '{resolved}' is outside all jail roots")

    def check(self, request: ActionRequest) -> PolicyDecision:
        """Evaluate ``request.target`` (or ``params['path']``) against this path jail."""
        target = request.target or str(request.params.get("path", ""))
        if not target:
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason="Missing target path for path-jail check",
                risk_level=RiskLevel.MEDIUM,
            )
        try:
            self.resolve_safe(target)
        except PathViolationError as exc:
            return PolicyDecision(
                effect=PermissionEffect.DENY,
                reason=str(exc),
                risk_level=RiskLevel.HIGH,
            )
        return PolicyDecision(
            effect=PermissionEffect.ALLOW,
            reason="Path verified within allowed jail root",
            risk_level=RiskLevel.LOW,
        )

    def _is_within_roots(self, resolved: Path) -> bool:
        for root in self._roots:
            try:
                resolved.relative_to(root)
                return True
            except ValueError:
                continue
        return False
