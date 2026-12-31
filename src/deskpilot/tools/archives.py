"""Safe zip and tar archive creation and extraction tool for DeskPilot-AI."""

from __future__ import annotations

import fnmatch
import hashlib
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


class ArchiveError(ValueError):
    """Raised on unsupported archive formats or unsafe member paths."""


@dataclass(frozen=True)
class ArchiveEntry:
    """Metadata describing a single member inside an archive."""

    name: str
    size_bytes: int
    compressed_bytes: int
    is_dir: bool


@dataclass(frozen=True)
class ArchiveSummary:
    """Summary returned after creating or extracting an archive."""

    archive_path: str
    format: str
    file_count: int
    total_bytes: int
    sha256: str


def _detect_format(path: Path) -> str:
    lower = path.name.lower()
    if lower.endswith(".zip"):
        return "zip"
    if lower.endswith((".tar.gz", ".tgz")):
        return "tar.gz"
    if lower.endswith((".tar.bz2", ".tbz2")):
        return "tar.bz2"
    if lower.endswith((".tar.xz", ".txz")):
        return "tar.xz"
    if lower.endswith(".tar"):
        return "tar"
    raise ArchiveError(f"Unsupported archive format: {path.name}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_target(dest_root: Path, member_name: str) -> Path:
    if member_name.startswith(("/", "\\")):
        raise ArchiveError(f"Unsafe absolute archive path: {member_name!r}")
    candidate = (dest_root / member_name).resolve()
    root_resolved = dest_root.resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise ArchiveError(f"Archive path escapes destination: {member_name!r}")
    return candidate


def _is_excluded(rel_path: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(Path(rel_path).name, pat) for pat in patterns)


class ArchiveTool:
    """Create, list, and safely extract zip and tar archives."""

    def create(
        self,
        source: Path,
        output_path: Path,
        *,
        exclude: Sequence[str] = ("__pycache__", "*.pyc", ".git"),
    ) -> ArchiveSummary:
        """Archive a file or directory into zip or tar(.gz/.bz2/.xz)."""
        src = Path(source).resolve()
        if not src.exists():
            raise FileNotFoundError(f"Source path not found: {src}")
        out = Path(output_path).resolve()
        fmt = _detect_format(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        files = self._collect_files(src, exclude)
        total_bytes = 0
        if fmt == "zip":
            with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for full, arcname in files:
                    zf.write(full, arcname=arcname)
                    total_bytes += full.stat().st_size
        else:
            mode = "w" if fmt == "tar" else f"w:{fmt.split('.')[1]}"
            with tarfile.open(out, mode) as tf:  # type: ignore[call-overload]
                for full, arcname in files:
                    tf.add(full, arcname=arcname)
                    total_bytes += full.stat().st_size
        return ArchiveSummary(
            archive_path=str(out),
            format=fmt,
            file_count=len(files),
            total_bytes=total_bytes,
            sha256=_sha256_file(out),
        )

    def list_entries(self, archive_path: Path) -> list[ArchiveEntry]:
        """Inspect members inside an archive without extracting."""
        path = Path(archive_path).resolve()
        fmt = _detect_format(path)
        entries: list[ArchiveEntry] = []
        if fmt == "zip":
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist():
                    entries.append(
                        ArchiveEntry(
                            name=info.filename,
                            size_bytes=info.file_size,
                            compressed_bytes=info.compress_size,
                            is_dir=info.is_dir(),
                        )
                    )
        else:
            with tarfile.open(path, "r:*") as tf:
                for member in tf.getmembers():
                    entries.append(
                        ArchiveEntry(
                            name=member.name,
                            size_bytes=member.size,
                            compressed_bytes=member.size,
                            is_dir=member.isdir(),
                        )
                    )
        return entries

    def extract(self, archive_path: Path, dest_dir: Path) -> ArchiveSummary:
        """Safely extract all archive members into dest_dir."""
        path = Path(archive_path).resolve()
        dest = Path(dest_dir).resolve()
        fmt = _detect_format(path)
        dest.mkdir(parents=True, exist_ok=True)
        file_count = 0
        total_bytes = 0
        if fmt == "zip":
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist():
                    target = _safe_target(dest, info.filename)
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
                        data = src_fh.read()
                        dst_fh.write(data)
                        total_bytes += len(data)
                    file_count += 1
        else:
            with tarfile.open(path, "r:*") as tf:
                members = tf.getmembers()
                for member in members:
                    if member.issym() or member.islnk():
                        raise ArchiveError(f"Refusing link member in archive: {member.name!r}")
                    _safe_target(dest, member.name)
                for member in members:
                    target = _safe_target(dest, member.name)
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    if not member.isfile():
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    extracted = tf.extractfile(member)
                    if extracted is not None:
                        data = extracted.read()
                        target.write_bytes(data)
                        total_bytes += len(data)
                        file_count += 1
        return ArchiveSummary(
            archive_path=str(path),
            format=fmt,
            file_count=file_count,
            total_bytes=total_bytes,
            sha256=_sha256_file(path),
        )

    @staticmethod
    def _collect_files(src: Path, exclude: Sequence[str]) -> list[tuple[Path, str]]:
        if src.is_file():
            return [(src, src.name)]
        collected: list[tuple[Path, str]] = []
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(src).as_posix()
            if _is_excluded(rel, exclude):
                continue
            collected.append((path, rel))
        return collected
