"""Sandboxed filesystem operations tool for DeskPilot-AI."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from deskpilot.core.exceptions import ResourceNotFoundError, ToolExecutionError
from deskpilot.core.models import StepRisk
from deskpilot.core.utils import format_bytes, resolve_sandbox_path
from deskpilot.tools.base import BaseTool, ToolActionSchema, ToolContext, ToolParamSchema, ToolSchema

FILE_TOOL_SCHEMA = ToolSchema(
    name="files",
    version="1.0.0",
    description="Sandboxed file and directory operations.",
    actions=(
        ToolActionSchema(
            name="list",
            description="List entries in a directory.",
            risk=StepRisk.SAFE,
            params=(
                ToolParamSchema("path", "string", default=".", description="Relative directory path"),
                ToolParamSchema("recursive", "bool", default=False, description="Recurse into subdirectories"),
            ),
        ),
        ToolActionSchema(
            name="stat",
            description="Inspect file or directory metadata.",
            risk=StepRisk.SAFE,
            params=(ToolParamSchema("path", "string", required=True),),
        ),
        ToolActionSchema(
            name="read",
            description="Read UTF-8 text contents from a file.",
            risk=StepRisk.SAFE,
            params=(
                ToolParamSchema("path", "string", required=True),
                ToolParamSchema("encoding", "string", default="utf-8"),
            ),
        ),
        ToolActionSchema(
            name="write",
            description="Write UTF-8 text contents to a file.",
            risk=StepRisk.MODERATE,
            reversible=True,
            params=(
                ToolParamSchema("path", "string", required=True),
                ToolParamSchema("content", "string", required=True),
                ToolParamSchema("encoding", "string", default="utf-8"),
            ),
        ),
        ToolActionSchema(
            name="mkdir",
            description="Create a directory inside the sandbox.",
            risk=StepRisk.LOW,
            reversible=True,
            params=(ToolParamSchema("path", "string", required=True),),
        ),
        ToolActionSchema(
            name="copy",
            description="Copy a file or directory within the sandbox.",
            risk=StepRisk.LOW,
            reversible=True,
            params=(
                ToolParamSchema("source", "string", required=True),
                ToolParamSchema("destination", "string", required=True),
                ToolParamSchema("overwrite", "bool", default=False),
            ),
        ),
        ToolActionSchema(
            name="move",
            description="Move or rename a file or directory within the sandbox.",
            risk=StepRisk.MODERATE,
            reversible=True,
            params=(
                ToolParamSchema("source", "string", required=True),
                ToolParamSchema("destination", "string", required=True),
                ToolParamSchema("overwrite", "bool", default=False),
            ),
        ),
        ToolActionSchema(
            name="delete",
            description="Delete a file or directory inside the sandbox.",
            risk=StepRisk.DESTRUCTIVE,
            params=(
                ToolParamSchema("path", "string", required=True),
                ToolParamSchema("recursive", "bool", default=False),
            ),
        ),
    ),
)


def _entry_info(path: Path, root: Path) -> dict[str, Any]:
    stat = path.stat()
    mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    return {
        "name": path.name,
        "path": path.relative_to(root).as_posix(),
        "is_dir": path.is_dir(),
        "size_bytes": stat.st_size,
        "size_human": format_bytes(stat.st_size),
        "modified_at": mtime,
    }


class FileOperationsTool(BaseTool):
    """Performs safe, sandbox-confined file operations with dry-run support."""

    def __init__(self) -> None:
        super().__init__(FILE_TOOL_SCHEMA)

    def _safe_path(self, raw: str, context: ToolContext) -> Path:
        return resolve_sandbox_path(
            raw,
            context.sandbox_root,
            allow_symlinks=context.allow_symlinks,
        )

    def _dispatch(
        self,
        action: str,
        params: dict[str, Any],
        context: ToolContext,
    ) -> tuple[Any, dict[str, Any] | None]:
        root = context.sandbox_root.expanduser().resolve(strict=False)

        if action == "list":
            target = self._safe_path(params["path"], context)
            if not target.exists():
                raise ResourceNotFoundError(f"Directory not found: {params['path']}")
            if not target.is_dir():
                raise ToolExecutionError(f"Path is not a directory: {params['path']}")
            iterator = target.rglob("*") if params["recursive"] else target.iterdir()
            entries = [_entry_info(p, root) for p in sorted(iterator)]
            return {"count": len(entries), "entries": entries}, None

        if action == "stat":
            target = self._safe_path(params["path"], context)
            if not target.exists():
                raise ResourceNotFoundError(f"Path not found: {params['path']}")
            return _entry_info(target, root), None

        if action == "read":
            target = self._safe_path(params["path"], context)
            if not target.is_file():
                raise ResourceNotFoundError(f"File not found: {params['path']}")
            size = target.stat().st_size
            if size > context.max_file_size_bytes:
                raise ToolExecutionError(
                    f"File exceeds max_file_size_bytes ({format_bytes(context.max_file_size_bytes)})"
                )
            content = target.read_text(encoding=params["encoding"])
            return {"path": params["path"], "size_bytes": size, "content": content}, None

        if action == "write":
            target = self._safe_path(params["path"], context)
            content: str = params["content"]
            encoded_len = len(content.encode(params["encoding"]))
            if encoded_len > context.max_file_size_bytes:
                raise ToolExecutionError("Content exceeds max_file_size_bytes limit")
            previous = target.read_text(encoding=params["encoding"]) if target.is_file() else None
            if not context.dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding=params["encoding"])
            undo = {"action": "restore_write", "path": params["path"], "previous_content": previous}
            return {"path": params["path"], "bytes_written": encoded_len}, undo

        if action == "mkdir":
            target = self._safe_path(params["path"], context)
            existed = target.exists()
            if not context.dry_run:
                target.mkdir(parents=True, exist_ok=True)
            undo = None if existed else {"action": "delete_empty_dir", "path": params["path"]}
            return {"path": params["path"], "created": not existed}, undo

        if action == "copy":
            src = self._safe_path(params["source"], context)
            dst = self._safe_path(params["destination"], context)
            if not src.exists():
                raise ResourceNotFoundError(f"Source not found: {params['source']}")
            if dst.exists() and not params["overwrite"]:
                raise ToolExecutionError(f"Destination already exists: {params['destination']}")
            if not context.dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if src.is_dir():
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
            undo = {"action": "delete", "path": params["destination"], "recursive": src.is_dir()}
            return {"source": params["source"], "destination": params["destination"]}, undo

        if action == "move":
            src = self._safe_path(params["source"], context)
            dst = self._safe_path(params["destination"], context)
            if not src.exists():
                raise ResourceNotFoundError(f"Source not found: {params['source']}")
            if dst.exists() and not params["overwrite"]:
                raise ToolExecutionError(f"Destination already exists: {params['destination']}")
            if not context.dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists() and params["overwrite"]:
                    if dst.is_dir():
                        shutil.rmtree(dst)
                    else:
                        dst.unlink()
                shutil.move(str(src), str(dst))
            undo = {"action": "move", "source": params["destination"], "destination": params["source"]}
            return {"source": params["source"], "destination": params["destination"]}, undo

        if action == "delete":
            target = self._safe_path(params["path"], context)
            if not target.exists():
                raise ResourceNotFoundError(f"Path not found: {params['path']}")
            if target == root:
                raise ToolExecutionError("Refusing to delete sandbox root")
            if target.is_dir():
                if not params["recursive"]:
                    raise ToolExecutionError("Refusing to delete directory without recursive=True")
                if not context.dry_run:
                    shutil.rmtree(target)
            elif not context.dry_run:
                target.unlink()
            return {"deleted": params["path"]}, None

        raise ToolExecutionError(f"Unsupported action: {action}")
