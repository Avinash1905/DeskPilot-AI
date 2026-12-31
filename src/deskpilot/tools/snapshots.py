"""Workspace snapshot backup, diff, and restore manager for DeskPilot-AI."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

_DEFAULT_EXCLUDES = (".git", ".git/*", "__pycache__", "__pycache__/*", "*.pyc", ".venv", ".venv/*")
_MANIFEST_NAME = "manifest.json"
_FILES_DIR = "files"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class SnapshotFile:
    """Single tracked file entry inside a snapshot manifest."""

    rel_path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class SnapshotManifest:
    """Metadata stored alongside every workspace snapshot."""

    snapshot_id: str
    label: str
    created_at: str
    source_root: str
    file_count: int
    total_bytes: int
    files: tuple[SnapshotFile, ...]


@dataclass(frozen=True)
class WorkspaceDiff:
    """File-level differences between a snapshot and the current workspace."""

    snapshot_id: str
    added: tuple[str, ...]
    removed: tuple[str, ...]
    modified: tuple[str, ...]

    @property
    def is_clean(self) -> bool:
        """Return True when the workspace matches the snapshot."""
        return not (self.added or self.removed or self.modified)


class SnapshotManager:
    """Create, inspect, diff, restore, and prune workspace snapshots."""

    def __init__(
        self,
        workspace_dir: Path,
        backup_dir: Path,
        *,
        excludes: Sequence[str] = _DEFAULT_EXCLUDES,
    ) -> None:
        self._workspace = Path(workspace_dir).resolve()
        self._backup_dir = Path(backup_dir).resolve()
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        self._excludes = tuple(excludes)

    def create(self, label: str = "manual") -> SnapshotManifest:
        """Capture a full copy of the workspace with a SHA-256 manifest."""
        now = datetime.now(timezone.utc)
        snapshot_id = now.strftime("%Y%m%dT%H%M%S%fZ")
        snap_root = self._backup_dir / snapshot_id
        files_root = snap_root / _FILES_DIR
        files_root.mkdir(parents=True, exist_ok=False)

        entries: list[SnapshotFile] = []
        total_bytes = 0
        for rel, full in self._scan_workspace().items():
            dest = files_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(full, dest)
            size = full.stat().st_size
            total_bytes += size
            entries.append(SnapshotFile(rel_path=rel, size_bytes=size, sha256=_sha256(full)))

        manifest = SnapshotManifest(
            snapshot_id=snapshot_id,
            label=label.strip() or "manual",
            created_at=now.isoformat(timespec="seconds"),
            source_root=str(self._workspace),
            file_count=len(entries),
            total_bytes=total_bytes,
            files=tuple(sorted(entries, key=lambda e: e.rel_path)),
        )
        payload = asdict(manifest)
        payload["files"] = [asdict(f) for f in manifest.files]
        (snap_root / _MANIFEST_NAME).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return manifest

    def list_snapshots(self) -> list[SnapshotManifest]:
        """Return all stored snapshots ordered newest first."""
        manifests: list[SnapshotManifest] = []
        for child in sorted(self._backup_dir.iterdir(), reverse=True):
            manifest_path = child / _MANIFEST_NAME
            if child.is_dir() and manifest_path.exists():
                manifests.append(self._load_manifest(manifest_path))
        return manifests

    def get_manifest(self, snapshot_id: str) -> SnapshotManifest:
        """Load the manifest for a specific snapshot ID."""
        manifest_path = self._backup_dir / snapshot_id / _MANIFEST_NAME
        if not manifest_path.exists():
            raise FileNotFoundError(f"Snapshot not found: {snapshot_id}")
        return self._load_manifest(manifest_path)

    def diff(self, snapshot_id: str) -> WorkspaceDiff:
        """Compare current workspace files against the specified snapshot."""
        manifest = self.get_manifest(snapshot_id)
        snap_hashes = {entry.rel_path: entry.sha256 for entry in manifest.files}
        live_files = self._scan_workspace()
        added: list[str] = []
        removed: list[str] = []
        modified: list[str] = []

        for rel, full in sorted(live_files.items()):
            if rel not in snap_hashes:
                added.append(rel)
            elif _sha256(full) != snap_hashes[rel]:
                modified.append(rel)
        for rel in sorted(snap_hashes):
            if rel not in live_files:
                removed.append(rel)

        return WorkspaceDiff(
            snapshot_id=snapshot_id,
            added=tuple(added),
            removed=tuple(removed),
            modified=tuple(modified),
        )

    def restore(self, snapshot_id: str, *, clean_extra: bool = False) -> int:
        """Restore workspace files from a snapshot and return restored count."""
        manifest = self.get_manifest(snapshot_id)
        files_root = self._backup_dir / snapshot_id / _FILES_DIR
        restored = 0
        expected_paths: set[str] = set()
        for entry in manifest.files:
            src = files_root / entry.rel_path
            dst = (self._workspace / entry.rel_path).resolve()
            if self._workspace not in dst.parents:
                raise ValueError(f"Unsafe restore target: {entry.rel_path!r}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            expected_paths.add(entry.rel_path)
            restored += 1
        if clean_extra:
            for rel, full in self._scan_workspace().items():
                if rel not in expected_paths:
                    full.unlink()
        return restored

    def prune(self, *, keep_last: int = 5) -> list[str]:
        """Delete oldest snapshots beyond keep_last and return removed IDs."""
        if keep_last < 1:
            raise ValueError("keep_last must be >= 1.")
        snapshots = self.list_snapshots()
        removed: list[str] = []
        for old in snapshots[keep_last:]:
            shutil.rmtree(self._backup_dir / old.snapshot_id)
            removed.append(old.snapshot_id)
        return removed

    def _scan_workspace(self) -> dict[str, Path]:
        result: dict[str, Path] = {}
        for path in sorted(self._workspace.rglob("*")):
            if not path.is_file():
                continue
            if path.resolve().is_relative_to(self._backup_dir):
                continue
            rel = path.relative_to(self._workspace).as_posix()
            if self._is_excluded(rel):
                continue
            result[rel] = path
        return result

    def _is_excluded(self, rel_path: str) -> bool:
        parts = rel_path.split("/")
        for pat in self._excludes:
            if fnmatch.fnmatch(rel_path, pat) or any(fnmatch.fnmatch(part, pat) for part in parts):
                return True
        return False

    @staticmethod
    def _load_manifest(path: Path) -> SnapshotManifest:
        raw = json.loads(path.read_text(encoding="utf-8"))
        files = tuple(SnapshotFile(**item) for item in raw.get("files", []))
        return SnapshotManifest(
            snapshot_id=str(raw["snapshot_id"]),
            label=str(raw["label"]),
            created_at=str(raw["created_at"]),
            source_root=str(raw["source_root"]),
            file_count=int(raw["file_count"]),
            total_bytes=int(raw["total_bytes"]),
            files=files,
        )
