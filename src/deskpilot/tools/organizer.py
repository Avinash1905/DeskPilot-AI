"""Bulk file renaming and directory organization tool."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from deskpilot.core.exceptions import ResourceNotFoundError, ToolExecutionError
from deskpilot.core.models import StepRisk
from deskpilot.core.utils import resolve_sandbox_path, sanitize_filename, slugify
from deskpilot.tools.base import BaseTool, ToolActionSchema, ToolContext, ToolParamSchema, ToolSchema

CATEGORY_MAP: dict[str, str] = {
    ".pdf": "documents",
    ".doc": "documents",
    ".docx": "documents",
    ".txt": "documents",
    ".md": "documents",
    ".csv": "data",
    ".json": "data",
    ".xml": "data",
    ".yaml": "data",
    ".yml": "data",
    ".xlsx": "spreadsheets",
    ".xls": "spreadsheets",
    ".png": "images",
    ".jpg": "images",
    ".jpeg": "images",
    ".gif": "images",
    ".svg": "images",
    ".webp": "images",
    ".mp3": "audio",
    ".wav": "audio",
    ".flac": "audio",
    ".mp4": "video",
    ".mov": "video",
    ".mkv": "video",
    ".zip": "archives",
    ".tar": "archives",
    ".gz": "archives",
    ".7z": "archives",
    ".py": "code",
    ".js": "code",
    ".ts": "code",
    ".rs": "code",
    ".go": "code",
}

ORGANIZER_TOOL_SCHEMA = ToolSchema(
    name="organizer",
    version="1.0.0",
    description="Plan and apply bulk file renaming and folder organization.",
    actions=(
        ToolActionSchema(
            name="plan",
            description="Preview how files in a directory would be organized.",
            risk=StepRisk.SAFE,
            params=(
                ToolParamSchema("directory", "string", default="."),
                ToolParamSchema("strategy", "string", default="category", choices=("category", "extension", "date")),
            ),
        ),
        ToolActionSchema(
            name="apply",
            description="Organize files in a directory using a grouping strategy.",
            risk=StepRisk.MODERATE,
            reversible=True,
            params=(
                ToolParamSchema("directory", "string", default="."),
                ToolParamSchema("strategy", "string", default="category", choices=("category", "extension", "date")),
            ),
        ),
        ToolActionSchema(
            name="bulk_rename",
            description="Rename files matching an optional glob using prefix, suffix, slugify, or regex.",
            risk=StepRisk.MODERATE,
            reversible=True,
            params=(
                ToolParamSchema("directory", "string", default="."),
                ToolParamSchema("glob", "string", default="*"),
                ToolParamSchema("prefix", "string", default=""),
                ToolParamSchema("suffix", "string", default=""),
                ToolParamSchema("replace_pattern", "string", default=""),
                ToolParamSchema("replace_with", "string", default=""),
                ToolParamSchema("slugify_stem", "bool", default=False),
                ToolParamSchema("sequence", "bool", default=False),
            ),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class MoveOperation:
    """Planned or executed file rename/move operation."""

    source: Path
    destination: Path

    def to_rel_dict(self, root: Path) -> dict[str, str]:
        return {
            "source": self.source.relative_to(root).as_posix(),
            "destination": self.destination.relative_to(root).as_posix(),
        }


def _dedupe_destination(destination: Path, reserved: set[Path]) -> Path:
    if destination not in reserved and not destination.exists():
        reserved.add(destination)
        return destination
    stem = destination.stem
    suffix = destination.suffix
    parent = destination.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if candidate not in reserved and not candidate.exists():
            reserved.add(candidate)
            return candidate
        counter += 1


def _target_bucket(file_path: Path, strategy: str) -> str:
    ext = file_path.suffix.lower()
    if strategy == "extension":
        return ext.lstrip(".") if ext else "no_extension"
    if strategy == "date":
        mtime = datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc)
        return mtime.strftime("%Y-%m")
    return CATEGORY_MAP.get(ext, "other")


def compute_organization_plan(directory: Path, strategy: str = "category") -> list[MoveOperation]:
    """Compute collision-free move operations for top-level files in directory."""
    reserved: set[Path] = set()
    operations: list[MoveOperation] = []
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        bucket = _target_bucket(entry, strategy)
        desired = directory / bucket / entry.name
        destination = _dedupe_destination(desired, reserved)
        if destination != entry:
            operations.append(MoveOperation(source=entry, destination=destination))
    return operations


def compute_bulk_rename_plan(
    directory: Path,
    *,
    glob_pattern: str = "*",
    prefix: str = "",
    suffix: str = "",
    replace_pattern: str = "",
    replace_with: str = "",
    slugify_stem: bool = False,
    sequence: bool = False,
) -> list[MoveOperation]:
    """Compute collision-free rename operations for files matching glob_pattern."""
    compiled = re.compile(replace_pattern) if replace_pattern else None
    matches = sorted(p for p in directory.glob(glob_pattern) if p.is_file())
    width = max(2, len(str(len(matches))))
    reserved: set[Path] = set()
    operations: list[MoveOperation] = []

    for index, entry in enumerate(matches, start=1):
        stem = entry.stem
        ext = entry.suffix
        if compiled is not None:
            stem = compiled.sub(replace_with, stem)
        if slugify_stem:
            stem = slugify(stem)
        seq_part = f"_{index:0{width}d}" if sequence else ""
        new_name = sanitize_filename(f"{prefix}{stem}{suffix}{seq_part}{ext}")
        desired = entry.parent / new_name
        if desired == entry:
            reserved.add(entry)
            continue
        destination = _dedupe_destination(desired, reserved)
        operations.append(MoveOperation(source=entry, destination=destination))
    return operations


class OrganizerTool(BaseTool):
    """Plans and executes reversible bulk rename and organization tasks."""

    def __init__(self) -> None:
        super().__init__(ORGANIZER_TOOL_SCHEMA)

    def _apply_operations(
        self,
        operations: list[MoveOperation],
        root: Path,
        dry_run: bool,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        executed: list[dict[str, str]] = []
        reverse_manifest: list[dict[str, str]] = []
        for op in operations:
            if not dry_run:
                op.destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(op.source), str(op.destination))
            rel = op.to_rel_dict(root)
            executed.append(rel)
            reverse_manifest.append({"source": rel["destination"], "destination": rel["source"]})
        data = {"count": len(executed), "operations": executed, "dry_run": dry_run}
        undo = {"action": "reverse_moves", "moves": list(reversed(reverse_manifest))}
        return data, undo

    def _dispatch(
        self,
        action: str,
        params: dict[str, Any],
        context: ToolContext,
    ) -> tuple[Any, dict[str, Any] | None]:
        root = context.sandbox_root.expanduser().resolve(strict=False)
        directory = resolve_sandbox_path(
            params["directory"],
            root,
            allow_symlinks=context.allow_symlinks,
        )
        if not directory.exists() or not directory.is_dir():
            raise ResourceNotFoundError(f"Directory not found: {params['directory']}")

        if action == "plan":
            ops = compute_organization_plan(directory, strategy=params["strategy"])
            return {
                "strategy": params["strategy"],
                "count": len(ops),
                "operations": [op.to_rel_dict(root) for op in ops],
            }, None

        if action == "apply":
            ops = compute_organization_plan(directory, strategy=params["strategy"])
            return self._apply_operations(ops, root, context.dry_run)

        if action == "bulk_rename":
            ops = compute_bulk_rename_plan(
                directory,
                glob_pattern=params["glob"],
                prefix=params["prefix"],
                suffix=params["suffix"],
                replace_pattern=params["replace_pattern"],
                replace_with=params["replace_with"],
                slugify_stem=params["slugify_stem"],
                sequence=params["sequence"],
            )
            return self._apply_operations(ops, root, context.dry_run)

        raise ToolExecutionError(f"Unsupported organizer action: {action}")
