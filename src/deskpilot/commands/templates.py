"""Reusable catalog of parameterized DeskPilot command templates."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from deskpilot.core.exceptions import ValidationError

_VAR_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class TemplateParam:
    """Describes a single placeholder parameter in a CommandTemplate."""

    name: str
    description: str
    required: bool = True
    default: str | None = None
    choices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CommandTemplate:
    """A documented, parameterized command template."""

    template_id: str
    title: str
    category: str
    pattern: str
    description: str
    params: tuple[TemplateParam, ...] = ()
    tags: frozenset[str] = field(default_factory=frozenset)
    example: str = ""

    def render(self, values: Mapping[str, Any] | None = None) -> str:
        """Validate parameter values and render the concrete command string."""
        provided = values or {}
        resolved: dict[str, str] = {}

        for param in self.params:
            if param.name in provided and provided[param.name] is not None:
                val = str(provided[param.name])
            elif param.default is not None:
                val = param.default
            elif param.required:
                raise ValidationError(
                    f"Template '{self.template_id}' requires parameter '{param.name}'",
                    context={"template_id": self.template_id, "param": param.name},
                )
            else:
                val = ""

            if param.choices and val not in param.choices:
                raise ValidationError(
                    f"Invalid value {val!r} for '{param.name}'; expected one of {param.choices}"
                )
            resolved[param.name] = val

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key in resolved:
                return resolved[key]
            if key in provided:
                return str(provided[key])
            raise ValidationError(f"Unbound placeholder '{key}' in template '{self.template_id}'")

        return _VAR_RE.sub(_replace, self.pattern).strip()

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "title": self.title,
            "category": self.category,
            "pattern": self.pattern,
            "description": self.description,
            "params": [
                {
                    "name": p.name,
                    "description": p.description,
                    "required": p.required,
                    "default": p.default,
                    "choices": list(p.choices),
                }
                for p in self.params
            ],
            "tags": sorted(self.tags),
            "example": self.example,
        }


def build_default_templates() -> list[CommandTemplate]:
    """Return DeskPilot-AI's built-in library of command templates."""
    return [
        CommandTemplate(
            template_id="files.organize_by_ext",
            title="Organize folder by file extension",
            category="files",
            pattern="organize {directory} --strategy={strategy}",
            description="Group files into subdirectories based on file type or extension.",
            params=(
                TemplateParam("directory", "Target folder inside sandbox"),
                TemplateParam("strategy", "Grouping strategy", required=False, default="extension", choices=("extension", "date", "category")),
            ),
            tags=frozenset({"files", "cleanup", "batch"}),
            example="organize downloads --strategy=category",
        ),
        CommandTemplate(
            template_id="files.bulk_rename_prefix",
            title="Bulk rename files with prefix",
            category="files",
            pattern="rename {directory} --prefix={prefix} --dry-run={dry_run}",
            description="Prepend a consistent prefix to all matching files in a directory.",
            params=(
                TemplateParam("directory", "Target folder inside sandbox"),
                TemplateParam("prefix", "Prefix text to prepend"),
                TemplateParam("dry_run", "Preview changes before applying", required=False, default="true", choices=("true", "false")),
            ),
            tags=frozenset({"files", "rename"}),
            example="rename invoices --prefix=2026_ --dry-run=true",
        ),
        CommandTemplate(
            template_id="files.move_safe",
            title="Move file safely",
            category="files",
            pattern="move {source} to {destination}",
            description="Move a single file or directory within the configured sandbox.",
            params=(
                TemplateParam("source", "Source relative path"),
                TemplateParam("destination", "Destination relative path"),
            ),
            tags=frozenset({"files", "move"}),
            example="move notes/todo.md to archive/todo.md",
        ),
        CommandTemplate(
            template_id="clipboard.format_json",
            title="Format clipboard JSON",
            category="clipboard",
            pattern="clipboard transform --mode={mode}",
            description="Apply a deterministic text transformation to the active clipboard entry.",
            params=(
                TemplateParam("mode", "Transform name", required=False, default="trim", choices=("trim", "upper", "lower", "slug", "pretty_json")),
            ),
            tags=frozenset({"clipboard", "text"}),
            example="clipboard transform --mode=pretty_json",
        ),
        CommandTemplate(
            template_id="windows.apply_layout",
            title="Apply window layout preset",
            category="windows",
            pattern="window layout {preset}",
            description="Arrange visible desktop windows according to a named layout preset.",
            params=(
                TemplateParam("preset", "Layout preset", required=False, default="split_vertical", choices=("split_vertical", "split_horizontal", "grid", "focus_main")),
            ),
            tags=frozenset({"windows", "workspace"}),
            example="window layout grid",
        ),
    ]


class TemplateCatalog:
    """Registry supporting lookup, filtering, search, and rendering of templates."""

    def __init__(self, *, load_defaults: bool = True) -> None:
        self._templates: dict[str, CommandTemplate] = {}
        if load_defaults:
            for template in build_default_templates():
                self.register(template)

    def register(self, template: CommandTemplate, *, overwrite: bool = False) -> None:
        """Add a template to the catalog."""
        if template.template_id in self._templates and not overwrite:
            raise ValidationError(f"Template '{template.template_id}' already registered")
        self._templates[template.template_id] = template

    def get(self, template_id: str) -> CommandTemplate:
        """Fetch a template by ID."""
        template = self._templates.get(template_id)
        if template is None:
            raise ValidationError(f"Unknown template ID: {template_id!r}")
        return template

    def list_templates(self, *, category: str | None = None, tag: str | None = None) -> list[CommandTemplate]:
        """List templates optionally filtered by category and/or tag."""
        items = [
            t
            for t in self._templates.values()
            if (category is None or t.category == category) and (tag is None or tag in t.tags)
        ]
        items.sort(key=lambda t: (t.category, t.template_id))
        return items

    def search(self, query: str) -> list[CommandTemplate]:
        """Case-insensitive substring search across ID, title, description, and tags."""
        needle = query.strip().lower()
        if not needle:
            return self.list_templates()
        matches = [
            t
            for t in self._templates.values()
            if needle in t.template_id.lower()
            or needle in t.title.lower()
            or needle in t.description.lower()
            or any(needle in tag.lower() for tag in t.tags)
        ]
        matches.sort(key=lambda t: (t.category, t.template_id))
        return matches

    def render(self, template_id: str, values: Mapping[str, Any] | None = None) -> str:
        """Look up and render a template in one step."""
        return self.get(template_id).render(values)

    def categories(self) -> tuple[str, ...]:
        """Return sorted unique category names."""
        return tuple(sorted({t.category for t in self._templates.values()}))

    def __len__(self) -> int:
        return len(self._templates)
