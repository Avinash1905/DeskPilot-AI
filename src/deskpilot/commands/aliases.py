"""Command alias and parameterized snippet expansion with cycle safety."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deskpilot.core.exceptions import ValidationError

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)(?::([^}]*))?\s*\}\}")
_ALIAS_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,63}$")


@dataclass(frozen=True, slots=True)
class AliasDefinition:
    """Represents a named command alias or parameterized snippet."""

    name: str
    template: str
    description: str = ""
    tags: frozenset[str] = field(default_factory=frozenset)

    def placeholders(self) -> tuple[str, ...]:
        """Return unique placeholder names referenced in the template."""
        seen: list[str] = []
        for match in _PLACEHOLDER_RE.finditer(self.template):
            key = match.group(1)
            if key not in seen:
                seen.append(key)
        return tuple(seen)

    def render(self, variables: Mapping[str, Any] | None = None) -> str:
        """Render the snippet template substituting placeholders and defaults."""
        values = variables or {}

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            default = match.group(2)
            if key in values:
                return str(values[key])
            if default is not None:
                return default
            raise ValidationError(
                f"Missing required variable '{key}' for alias '{self.name}'",
                context={"alias": self.name, "variable": key},
            )

        return _PLACEHOLDER_RE.sub(_replace, self.template)

    def to_dict(self) -> dict[str, Any]:
        """Serialize alias definition to a JSON-compatible dictionary."""
        return {
            "name": self.name,
            "template": self.template,
            "description": self.description,
            "tags": sorted(self.tags),
        }


class AliasExpander:
    """Stores aliases/snippets and expands commands recursively without cycles."""

    def __init__(self, *, max_depth: int = 8) -> None:
        if max_depth < 1:
            raise ValueError("max_depth must be >= 1")
        self.max_depth = max_depth
        self._aliases: dict[str, AliasDefinition] = {}

    def register(
        self,
        name: str,
        template: str,
        *,
        description: str = "",
        tags: set[str] | frozenset[str] | None = None,
        overwrite: bool = True,
    ) -> AliasDefinition:
        """Register a named alias or snippet template."""
        clean_name = name.strip()
        if not _ALIAS_NAME_RE.match(clean_name):
            raise ValidationError(f"Invalid alias name: {name!r}")
        if not template.strip():
            raise ValidationError(f"Alias template for '{clean_name}' cannot be empty")
        if clean_name in self._aliases and not overwrite:
            raise ValidationError(f"Alias '{clean_name}' already exists")
        definition = AliasDefinition(
            name=clean_name,
            template=template.strip(),
            description=description,
            tags=frozenset(tags) if tags else frozenset(),
        )
        self._aliases[clean_name] = definition
        return definition

    def remove(self, name: str) -> bool:
        """Remove an alias; return True if present."""
        return self._aliases.pop(name, None) is not None

    def get(self, name: str) -> AliasDefinition | None:
        """Look up an alias definition by name."""
        return self._aliases.get(name)

    def list_aliases(self, *, tag: str | None = None) -> list[AliasDefinition]:
        """List registered aliases sorted alphabetically."""
        items = [
            a for a in self._aliases.values() if tag is None or tag in a.tags
        ]
        items.sort(key=lambda a: a.name)
        return items

    def expand(
        self,
        raw_text: str,
        *,
        variables: Mapping[str, Any] | None = None,
    ) -> str:
        """Expand leading alias tokens recursively up to max_depth."""
        current = raw_text.strip()
        if not current:
            return current

        seen: list[str] = []
        for _ in range(self.max_depth):
            parts = current.split(" ", 1)
            head = parts[0]
            tail = parts[1] if len(parts) > 1 else ""
            definition = self._aliases.get(head)
            if definition is None:
                return current
            if head in seen:
                chain = " -> ".join([*seen, head])
                raise ValidationError(f"Circular alias expansion detected: {chain}")
            seen.append(head)
            merged_vars = dict(variables) if variables else {}
            if tail and "args" not in merged_vars:
                merged_vars["args"] = tail
            rendered = definition.render(merged_vars)
            if tail and "{{args" not in definition.template and "{{ args" not in definition.template:
                current = f"{rendered} {tail}".strip()
            else:
                current = rendered.strip()

        raise ValidationError(
            f"Alias expansion exceeded max_depth ({self.max_depth})",
            context={"chain": seen},
        )

    def expand_snippet(self, name: str, variables: Mapping[str, Any] | None = None) -> str:
        """Expand a named snippet directly and fail if not registered."""
        definition = self._aliases.get(name)
        if definition is None:
            raise ValidationError(f"Unknown alias or snippet: {name!r}")
        return definition.render(variables)

    def save(self, path: Path | str) -> None:
        """Persist aliases to a JSON file."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = [a.to_dict() for a in self.list_aliases()]
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def load(self, path: Path | str, *, overwrite: bool = True) -> int:
        """Load aliases from a JSON file and return the count imported."""
        target = Path(path)
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, list):
            raise ValidationError("Alias file must contain a JSON array")
        count = 0
        for item in payload:
            self.register(
                str(item["name"]),
                str(item["template"]),
                description=str(item.get("description", "")),
                tags=set(item.get("tags", ())),
                overwrite=overwrite,
            )
            count += 1
        return count
