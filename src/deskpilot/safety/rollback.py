"""Transactional rollback journal for reversing DeskPilot filesystem mutations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
from pathlib import Path
import shutil
import uuid


class MutationKind(str, Enum):
    """Filesystem mutations tracked and reversible by ``RollbackJournal``."""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"
    MOVE = "move"


@dataclass(slots=True)
class JournalEntry:
    """Single recorded filesystem mutation paired with its rollback metadata."""

    entry_id: str
    kind: MutationKind
    path: str
    destination: str | None = None
    backup_bytes: bytes | None = None
    backup_sha256: str | None = None
    existed_before: bool = False
    rolled_back: bool = False
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class RollbackResult:
    """Summary returned after rolling back journal entries."""

    reverted_count: int
    skipped_count: int
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """Return True when rollback completed without filesystem errors."""
        return not self.errors


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RollbackJournal:
    """Records pre-mutation file snapshots and reverses changes in LIFO order."""

    def __init__(self, *, journal_id: str | None = None) -> None:
        self.journal_id = journal_id or uuid.uuid4().hex
        self._entries: list[JournalEntry] = []

    @property
    def entries(self) -> tuple[JournalEntry, ...]:
        """Return an immutable snapshot of journaled mutations."""
        return tuple(self._entries)

    def record_before_create(self, target: str | Path) -> JournalEntry:
        """Capture state prior to creating ``target`` (tracks overwrite backups if present)."""
        path = Path(target)
        existed = path.exists() and path.is_file()
        backup = path.read_bytes() if existed else None
        entry = JournalEntry(
            entry_id=uuid.uuid4().hex,
            kind=MutationKind.MODIFY if existed else MutationKind.CREATE,
            path=str(path),
            backup_bytes=backup,
            backup_sha256=_sha256(backup) if backup is not None else None,
            existed_before=existed,
        )
        self._entries.append(entry)
        return entry

    def record_before_modify(self, target: str | Path) -> JournalEntry:
        """Capture existing contents before modifying ``target``."""
        path = Path(target)
        if not path.exists() or not path.is_file():
            return self.record_before_create(path)
        backup = path.read_bytes()
        entry = JournalEntry(
            entry_id=uuid.uuid4().hex,
            kind=MutationKind.MODIFY,
            path=str(path),
            backup_bytes=backup,
            backup_sha256=_sha256(backup),
            existed_before=True,
        )
        self._entries.append(entry)
        return entry

    def record_before_delete(self, target: str | Path) -> JournalEntry:
        """Snapshot ``target`` bytes before deleting the file."""
        path = Path(target)
        existed = path.exists() and path.is_file()
        backup = path.read_bytes() if existed else None
        entry = JournalEntry(
            entry_id=uuid.uuid4().hex,
            kind=MutationKind.DELETE,
            path=str(path),
            backup_bytes=backup,
            backup_sha256=_sha256(backup) if backup is not None else None,
            existed_before=existed,
        )
        self._entries.append(entry)
        return entry

    def record_before_move(self, source: str | Path, destination: str | Path) -> JournalEntry:
        """Record a move operation from ``source`` to ``destination``."""
        src = Path(source)
        dest = Path(destination)
        dest_existed = dest.exists() and dest.is_file()
        dest_backup = dest.read_bytes() if dest_existed else None
        entry = JournalEntry(
            entry_id=uuid.uuid4().hex,
            kind=MutationKind.MOVE,
            path=str(src),
            destination=str(dest),
            backup_bytes=dest_backup,
            backup_sha256=_sha256(dest_backup) if dest_backup is not None else None,
            existed_before=dest_existed,
        )
        self._entries.append(entry)
        return entry

    def rollback_all(self) -> RollbackResult:
        """Revert every un-reverted mutation in reverse chronological (LIFO) order."""
        reverted = 0
        skipped = 0
        errors: list[str] = []

        for entry in reversed(self._entries):
            if entry.rolled_back:
                skipped += 1
                continue
            try:
                self._revert_entry(entry)
                entry.rolled_back = True
                reverted += 1
            except OSError as exc:
                errors.append(f"{entry.kind.value} {entry.path}: {exc}")

        return RollbackResult(reverted_count=reverted, skipped_count=skipped, errors=tuple(errors))

    def _revert_entry(self, entry: JournalEntry) -> None:
        target = Path(entry.path)
        if entry.kind == MutationKind.CREATE:
            if target.exists() and target.is_file():
                target.unlink()
            return

        if entry.kind in {MutationKind.MODIFY, MutationKind.DELETE}:
            if entry.existed_before and entry.backup_bytes is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(entry.backup_bytes)
            return

        if entry.kind == MutationKind.MOVE and entry.destination is not None:
            dest = Path(entry.destination)
            if dest.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(target))
            if entry.existed_before and entry.backup_bytes is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(entry.backup_bytes)

    def clear(self) -> None:
        """Commit the transaction by discarding all recorded snapshots."""
        self._entries.clear()
