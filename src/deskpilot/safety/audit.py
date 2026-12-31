"""Tamper-evident SHA-256 hash-chained audit log for DeskPilot safety events."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64


def _compute_entry_hash(
    sequence: int,
    timestamp: str,
    actor: str,
    action: str,
    outcome: str,
    details: dict[str, Any],
    prev_hash: str,
) -> str:
    canonical = json.dumps(
        {
            "sequence": sequence,
            "timestamp": timestamp,
            "actor": actor,
            "action": action,
            "outcome": outcome,
            "details": details,
            "prev_hash": prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Single immutable record chained to its predecessor via SHA-256."""

    sequence: int
    timestamp: str
    actor: str
    action: str
    outcome: str
    prev_hash: str
    entry_hash: str
    details: dict[str, Any] = field(default_factory=dict)

    def recompute_hash(self) -> str:
        """Recalculate the expected SHA-256 hash for this entry's fields."""
        return _compute_entry_hash(
            self.sequence,
            self.timestamp,
            self.actor,
            self.action,
            self.outcome,
            self.details,
            self.prev_hash,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this audit entry into a JSON-compatible dictionary."""
        return {
            "sequence": self.sequence,
            "timestamp": self.timestamp,
            "actor": self.actor,
            "action": self.action,
            "outcome": self.outcome,
            "details": dict(self.details),
            "prev_hash": self.prev_hash,
            "entry_hash": self.entry_hash,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuditEntry:
        """Deserialize an ``AuditEntry`` from a dictionary."""
        return cls(
            sequence=int(data["sequence"]),
            timestamp=str(data["timestamp"]),
            actor=str(data["actor"]),
            action=str(data["action"]),
            outcome=str(data["outcome"]),
            details=dict(data.get("details", {})),
            prev_hash=str(data["prev_hash"]),
            entry_hash=str(data["entry_hash"]),
        )


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Integrity verification outcome emitted by ``AuditLog.verify``."""

    valid: bool
    entries_checked: int
    broken_at_sequence: int | None = None
    reason: str = "Audit chain integrity verified"


class AuditLog:
    """Append-only hash-chained audit trail with optional JSONL persistence."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._entries: list[AuditEntry] = []
        if self._path is not None and self._path.exists():
            self._load()

    @property
    def entries(self) -> tuple[AuditEntry, ...]:
        """Return an immutable snapshot of all audit entries."""
        return tuple(self._entries)

    @property
    def tip_hash(self) -> str:
        """Return the hash of the most recent entry, or ``GENESIS_HASH`` if empty."""
        return self._entries[-1].entry_hash if self._entries else GENESIS_HASH

    def append(
        self,
        actor: str,
        action: str,
        outcome: str,
        *,
        details: dict[str, Any] | None = None,
        timestamp: datetime | None = None,
    ) -> AuditEntry:
        """Append a signed record linked to the previous entry hash."""
        seq = len(self._entries) + 1
        stamp = (timestamp or datetime.now(timezone.utc)).isoformat()
        payload = dict(details or {})
        prev_hash = self.tip_hash
        entry_hash = _compute_entry_hash(seq, stamp, actor, action, outcome, payload, prev_hash)
        entry = AuditEntry(
            sequence=seq,
            timestamp=stamp,
            actor=actor,
            action=action,
            outcome=outcome,
            details=payload,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        self._entries.append(entry)
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry.to_dict(), sort_keys=True) + "\n")
        return entry

    def verify(self) -> VerificationResult:
        """Verify sequential linkage and SHA-256 integrity across the full chain."""
        expected_prev = GENESIS_HASH
        for idx, entry in enumerate(self._entries, start=1):
            if entry.sequence != idx:
                return VerificationResult(
                    False,
                    idx,
                    broken_at_sequence=entry.sequence,
                    reason=f"Sequence gap: expected {idx}, found {entry.sequence}",
                )
            if entry.prev_hash != expected_prev:
                return VerificationResult(
                    False,
                    idx,
                    broken_at_sequence=entry.sequence,
                    reason=f"prev_hash mismatch at sequence {entry.sequence}",
                )
            if entry.recompute_hash() != entry.entry_hash:
                return VerificationResult(
                    False,
                    idx,
                    broken_at_sequence=entry.sequence,
                    reason=f"Entry payload tampered at sequence {entry.sequence}",
                )
            expected_prev = entry.entry_hash
        return VerificationResult(True, len(self._entries))

    def query(
        self,
        *,
        actor: str | None = None,
        action: str | None = None,
        outcome: str | None = None,
        limit: int = 100,
    ) -> list[AuditEntry]:
        """Filter audit entries newest-first by actor, action, or outcome."""
        matches: list[AuditEntry] = []
        for entry in reversed(self._entries):
            if actor is not None and entry.actor != actor:
                continue
            if action is not None and entry.action != action:
                continue
            if outcome is not None and entry.outcome != outcome:
                continue
            matches.append(entry)
            if len(matches) >= limit:
                break
        return matches

    def _load(self) -> None:
        assert self._path is not None
        with self._path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                self._entries.append(AuditEntry.from_dict(json.loads(stripped)))
