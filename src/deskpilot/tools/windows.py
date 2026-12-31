"""Window geometry, focus management, and tiling layout presets."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

from deskpilot.core.exceptions import ResourceNotFoundError, ToolExecutionError
from deskpilot.core.models import StepRisk
from deskpilot.tools.base import BaseTool, ToolActionSchema, ToolContext, ToolParamSchema, ToolSchema

LAYOUT_PRESETS = ("split_vertical", "split_horizontal", "grid", "focus_main", "maximize_active")

WINDOW_TOOL_SCHEMA = ToolSchema(
    name="windows",
    version="1.0.0",
    description="Inspect, focus, move, and tile desktop windows.",
    actions=(
        ToolActionSchema(
            name="list",
            description="List tracked windows and current focus state.",
            risk=StepRisk.SAFE,
        ),
        ToolActionSchema(
            name="focus",
            description="Focus a window by ID or title/app query.",
            risk=StepRisk.SAFE,
            reversible=True,
            params=(ToolParamSchema("query", "string", required=True),),
        ),
        ToolActionSchema(
            name="apply_layout",
            description="Arrange visible windows according to a named layout preset.",
            risk=StepRisk.LOW,
            reversible=True,
            params=(
                ToolParamSchema("layout", "string", default="split_vertical", choices=LAYOUT_PRESETS),
                ToolParamSchema("padding", "int", default=0),
            ),
        ),
        ToolActionSchema(
            name="restore",
            description="Restore windows from a saved snapshot dictionary.",
            risk=StepRisk.LOW,
            params=(ToolParamSchema("snapshot", "dict", required=True),),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Rect:
    """Screen-space rectangle measured in pixels."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ToolExecutionError("Window dimensions must be positive")

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(slots=True)
class WindowInfo:
    """State descriptor for a tracked desktop window."""

    window_id: str
    title: str
    app_name: str
    bounds: Rect
    focused: bool = False
    minimized: bool = False

    def snapshot(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "bounds": self.bounds.to_dict(),
            "focused": self.focused,
            "minimized": self.minimized,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "title": self.title,
            "app_name": self.app_name,
            "bounds": self.bounds.to_dict(),
            "focused": self.focused,
            "minimized": self.minimized,
        }


def compute_layout_rects(
    count: int,
    workspace: Rect,
    layout: str,
    *,
    padding: int = 0,
) -> list[Rect]:
    """Calculate tile rectangles for `count` visible windows inside `workspace`."""
    if count <= 0:
        return []
    pad = max(0, padding)
    inner_x = workspace.x + pad
    inner_y = workspace.y + pad
    inner_w = max(1, workspace.width - 2 * pad)
    inner_h = max(1, workspace.height - 2 * pad)

    if count == 1 or layout == "maximize_active":
        return [Rect(inner_x, inner_y, inner_w, inner_h) for _ in range(count)]

    if layout == "split_vertical":
        total_gap = pad * (count - 1)
        col_w = max(1, (inner_w - total_gap) // count)
        return [Rect(inner_x + i * (col_w + pad), inner_y, col_w, inner_h) for i in range(count)]

    if layout == "split_horizontal":
        total_gap = pad * (count - 1)
        row_h = max(1, (inner_h - total_gap) // count)
        return [Rect(inner_x, inner_y + i * (row_h + pad), inner_w, row_h) for i in range(count)]

    if layout == "focus_main":
        main_w = max(1, int(inner_w * 0.65) - pad)
        side_x = inner_x + main_w + pad
        side_w = max(1, inner_w - main_w - pad)
        side_count = count - 1
        side_h = max(1, (inner_h - pad * (side_count - 1)) // side_count)
        rects = [Rect(inner_x, inner_y, main_w, inner_h)]
        for i in range(side_count):
            rects.append(Rect(side_x, inner_y + i * (side_h + pad), side_w, side_h))
        return rects

    if layout == "grid":
        cols = math.ceil(math.sqrt(count))
        rows = math.ceil(count / cols)
        cell_w = max(1, (inner_w - pad * (cols - 1)) // cols)
        cell_h = max(1, (inner_h - pad * (rows - 1)) // rows)
        rects = []
        for idx in range(count):
            r, c = divmod(idx, cols)
            rects.append(Rect(inner_x + c * (cell_w + pad), inner_y + r * (cell_h + pad), cell_w, cell_h))
        return rects

    raise ToolExecutionError(f"Unsupported window layout preset: {layout!r}")


class WindowManager:
    """In-memory window layout and focus coordinator."""

    def __init__(self, workspace: Rect | None = None) -> None:
        self.workspace = workspace or Rect(0, 0, 1920, 1080)
        self._windows: dict[str, WindowInfo] = {}

    def register(self, window: WindowInfo) -> None:
        """Track a window descriptor."""
        self._windows[window.window_id] = window

    def list_windows(self, *, include_minimized: bool = True) -> list[WindowInfo]:
        """Return tracked windows ordered by ID."""
        items = [w for w in self._windows.values() if include_minimized or not w.minimized]
        items.sort(key=lambda w: w.window_id)
        return items

    def focused_window(self) -> WindowInfo | None:
        """Return the currently focused window, if any."""
        for window in self._windows.values():
            if window.focused:
                return window
        return None

    def capture_snapshot(self) -> dict[str, Any]:
        """Capture window positions and focus states for rollback."""
        return {"windows": [w.snapshot() for w in self._windows.values()]}

    def restore_snapshot(self, snapshot: dict[str, Any]) -> int:
        """Restore window geometry and focus states from a snapshot."""
        entries = snapshot.get("windows", [])
        restored = 0
        for item in entries:
            win = self._windows.get(item["window_id"])
            if win is None:
                continue
            b = item["bounds"]
            win.bounds = Rect(x=int(b["x"]), y=int(b["y"]), width=int(b["width"]), height=int(b["height"]))
            win.focused = bool(item.get("focused", False))
            win.minimized = bool(item.get("minimized", False))
            restored += 1
        return restored

    def focus(self, query: str) -> WindowInfo:
        """Focus the best matching window by exact ID or case-insensitive title/app."""
        needle = query.strip().lower()
        target = self._windows.get(query)
        if target is None:
            candidates = [
                w
                for w in self._windows.values()
                if needle in w.title.lower() or needle in w.app_name.lower()
            ]
            if not candidates:
                raise ResourceNotFoundError(f"No window matching query: {query!r}")
            candidates.sort(key=lambda w: (not w.title.lower().startswith(needle), w.title.lower()))
            target = candidates[0]

        for win in self._windows.values():
            win.focused = win.window_id == target.window_id
        target.minimized = False
        return target

    def apply_layout(self, layout: str, *, padding: int = 0, dry_run: bool = False) -> list[dict[str, Any]]:
        """Apply a tiling layout preset to all non-minimized windows."""
        visible = self.list_windows(include_minimized=False)
        if not visible:
            return []
        # Keep currently focused window first for focus_main layouts
        visible.sort(key=lambda w: (not w.focused, w.window_id))
        rects = compute_layout_rects(len(visible), self.workspace, layout, padding=padding)
        assignments: list[dict[str, Any]] = []
        for win, rect in zip(visible, rects, strict=True):
            if not dry_run:
                win.bounds = replace(rect)
            assignments.append({"window_id": win.window_id, "title": win.title, "bounds": rect.to_dict()})
        return assignments


class WindowManagerTool(BaseTool):
    """Tool adapter exposing WindowManager actions."""

    def __init__(self, manager: WindowManager | None = None) -> None:
        super().__init__(WINDOW_TOOL_SCHEMA)
        self.manager = manager or WindowManager()

    def _dispatch(
        self,
        action: str,
        params: dict[str, Any],
        context: ToolContext,
    ) -> tuple[Any, dict[str, Any] | None]:
        if action == "list":
            windows = [w.to_dict() for w in self.manager.list_windows()]
            return {"count": len(windows), "windows": windows}, None

        if action == "focus":
            previous = self.manager.focused_window()
            prev_id = previous.window_id if previous else None
            if context.dry_run:
                return {"query": params["query"], "previous_focus": prev_id}, {"action": "focus", "query": prev_id}
            target = self.manager.focus(params["query"])
            undo = {"action": "focus", "query": prev_id} if prev_id else None
            return {"focused": target.to_dict(), "previous_focus": prev_id}, undo

        if action == "apply_layout":
            snapshot = self.manager.capture_snapshot()
            assignments = self.manager.apply_layout(
                params["layout"],
                padding=params["padding"],
                dry_run=context.dry_run,
            )
            return {
                "layout": params["layout"],
                "count": len(assignments),
                "windows": assignments,
            }, {"action": "restore", "snapshot": snapshot}

        if action == "restore":
            restored = 0 if context.dry_run else self.manager.restore_snapshot(params["snapshot"])
            return {"restored": restored}, None

        raise ToolExecutionError(f"Unsupported window action: {action}")
