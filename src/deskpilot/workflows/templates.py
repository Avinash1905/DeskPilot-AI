"""Variable interpolation and lightweight expression templating for workflows."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Callable

from deskpilot.workflows.base import WorkflowError

_PLACEHOLDER_RE = re.compile(r"\{\{\s*(.+?)\s*\}\}")
_WHOLE_PLACEHOLDER_RE = re.compile(r"^\{\{\s*(.+?)\s*\}\}$")

FilterFunc = Callable[..., Any]


class TemplateError(WorkflowError):
    """Raised when a workflow template expression fails to resolve or render."""


class FilterRegistry:
    """Registry of pure transformation filters usable in ``{{ expr | filter }}``."""

    def __init__(self) -> None:
        self._filters: dict[str, FilterFunc] = {}
        self._register_defaults()

    def register(self, name: str, func: FilterFunc) -> None:
        """Register or replace a named template filter."""
        self._filters[name] = func

    def get(self, name: str) -> FilterFunc:
        """Look up a registered filter by name or raise ``TemplateError``."""
        if name not in self._filters:
            raise TemplateError(f"Unknown template filter: '{name}'")
        return self._filters[name]

    def _register_defaults(self) -> None:
        self._filters["upper"] = lambda v: str(v).upper()
        self._filters["lower"] = lambda v: str(v).lower()
        self._filters["strip"] = lambda v: str(v).strip()
        self._filters["title"] = lambda v: str(v).title()
        self._filters["length"] = lambda v: len(v) if v is not None else 0
        self._filters["json"] = lambda v: json.dumps(v, sort_keys=True)
        self._filters["default"] = lambda v, fallback="": fallback if v in (None, "") else v
        self._filters["join"] = lambda v, sep=", ": sep.join(str(item) for item in v)
        self._filters["int"] = lambda v: int(v)
        self._filters["float"] = lambda v: float(v)
        self._filters["bool"] = lambda v: bool(v)


def _lookup_path(context: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Resolve dotted keys (including list/dict indexing) against ``context``."""
    parts = [segment.strip() for segment in path.split(".") if segment.strip()]
    if not parts:
        return False, None
    current: Any = context
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, (list, tuple)) and part.isdigit():
            idx = int(part)
            if 0 <= idx < len(current):
                current = current[idx]
            else:
                return False, None
        elif hasattr(current, part) and not part.startswith("_"):
            current = getattr(current, part)
        else:
            return False, None
    return True, current


def _parse_filter_call(segment: str) -> tuple[str, list[Any]]:
    """Parse ``filter_name:arg1,arg2`` syntax into name and parsed arguments."""
    if ":" not in segment:
        return segment.strip(), []
    name, raw_args = segment.split(":", 1)
    args: list[Any] = []
    for item in raw_args.split(","):
        token = item.strip()
        if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
            args.append(token[1:-1])
        elif token.isdigit():
            args.append(int(token))
        elif token.lower() in {"true", "false"}:
            args.append(token.lower() == "true")
        else:
            args.append(token)
    return name.strip(), args


@dataclass(slots=True)
class TemplateEngine:
    """Renders ``{{ variable | filter }}`` placeholders safely without ``eval``."""

    filters: FilterRegistry | None = None
    strict: bool = False

    def __post_init__(self) -> None:
        if self.filters is None:
            self.filters = FilterRegistry()

    def evaluate(self, expression: str, context: dict[str, Any]) -> Any:
        """Evaluate a single template expression and return the typed value."""
        segments = [part.strip() for part in expression.split("|")]
        root_expr = segments[0]

        if len(root_expr) >= 2 and root_expr[0] == root_expr[-1] and root_expr[0] in ("'", '"'):
            value: Any = root_expr[1:-1]
        else:
            found, value = _lookup_path(context, root_expr)
            if not found:
                has_default = any(seg.startswith("default") for seg in segments[1:])
                if self.strict and not has_default:
                    raise TemplateError(f"Unresolved template variable: '{root_expr}'")
                value = None

        assert self.filters is not None
        for filter_seg in segments[1:]:
            if not filter_seg:
                continue
            name, args = _parse_filter_call(filter_seg)
            func = self.filters.get(name)
            try:
                value = func(value, *args)
            except Exception as exc:
                raise TemplateError(f"Filter '{name}' failed: {exc}") from exc
        return value

    def render_string(self, template: str, context: dict[str, Any]) -> Any:
        """Render a template string; preserves native types for whole-string tokens."""
        whole = _WHOLE_PLACEHOLDER_RE.match(template.strip())
        if whole:
            return self.evaluate(whole.group(1), context)

        def _replace(match: re.Match[str]) -> str:
            rendered = self.evaluate(match.group(1), context)
            return "" if rendered is None else str(rendered)

        return _PLACEHOLDER_RE.sub(_replace, template)

    def render(self, value: Any, context: dict[str, Any]) -> Any:
        """Recursively interpolate templates inside strings, lists, tuples, and dicts."""
        if isinstance(value, str):
            return self.render_string(value, context)
        if isinstance(value, list):
            return [self.render(item, context) for item in value]
        if isinstance(value, tuple):
            return tuple(self.render(item, context) for item in value)
        if isinstance(value, dict):
            return {key: self.render(val, context) for key, val in value.items()}
        return value


def interpolate_mapping(
    mapping: dict[str, Any],
    context: dict[str, Any],
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Convenience helper returning a rendered copy of ``mapping``."""
    engine = TemplateEngine(strict=strict)
    result = engine.render(mapping, context)
    assert isinstance(result, dict)
    return result
