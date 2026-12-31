"""Macro recording, playback rendering, and JSON serialization."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from deskpilot.core.exceptions import MacroError

MACRO_SCHEMA_VERSION = 1
_PARAM_RE = re.compile(r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class MacroStep:
    """Single recorded command entry within a Macro."""

    command: str
    delay_ms: int = 0
    note: str = ""
    continue_on_error: bool = False

    def __post_init__(self) -> None:
        if not self.command.strip():
            raise MacroError("MacroStep command cannot be empty")
        if self.delay_ms < 0:
            raise MacroError("MacroStep delay_ms cannot be negative")

    def render(self, params: Mapping[str, Any]) -> str:
        """Substitute `${param}` tokens in the step command."""

        def _sub(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in params:
                raise MacroError(f"Missing macro parameter: {key!r}")
            return str(params[key])

        return _PARAM_RE.sub(_sub, self.command)

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "delay_ms": self.delay_ms,
            "note": self.note,
            "continue_on_error": self.continue_on_error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MacroStep:
        try:
            return cls(
                command=str(data["command"]),
                delay_ms=int(data.get("delay_ms", 0)),
                note=str(data.get("note", "")),
                continue_on_error=bool(data.get("continue_on_error", False)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise MacroError(f"Invalid macro step payload: {exc}") from exc


@dataclass(frozen=True, slots=True)
class Macro:
    """Named sequence of replayable DeskPilot commands."""

    name: str
    steps: tuple[MacroStep, ...]
    description: str = ""
    tags: frozenset[str] = field(default_factory=frozenset)
    schema_version: int = MACRO_SCHEMA_VERSION
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise MacroError("Macro name cannot be empty")
        if not self.steps:
            raise MacroError(f"Macro '{self.name}' must contain at least one step")

    def required_params(self) -> tuple[str, ...]:
        """Return sorted unique parameter placeholders across all steps."""
        found: set[str] = set()
        for step in self.steps:
            found.update(_PARAM_RE.findall(step.command))
        return tuple(sorted(found))

    def render_commands(self, params: Mapping[str, Any] | None = None) -> list[str]:
        """Render all step commands using the provided parameter mapping."""
        values = params or {}
        return [step.render(values) for step in self.steps]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "description": self.description,
            "tags": sorted(self.tags),
            "created_at": self.created_at,
            "steps": [step.to_dict() for step in self.steps],
        }

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize the macro to formatted JSON."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Macro:
        try:
            version = int(data.get("schema_version", MACRO_SCHEMA_VERSION))
            if version != MACRO_SCHEMA_VERSION:
                raise MacroError(f"Unsupported macro schema version: {version}")
            raw_steps = data["steps"]
            if not isinstance(raw_steps, list):
                raise MacroError("Macro 'steps' field must be a list")
            steps = tuple(MacroStep.from_dict(s) for s in raw_steps)
            return cls(
                name=str(data["name"]),
                steps=steps,
                description=str(data.get("description", "")),
                tags=frozenset(str(t) for t in data.get("tags", ())),
                schema_version=version,
                created_at=str(data.get("created_at", datetime.now(timezone.utc).isoformat())),
            )
        except MacroError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise MacroError(f"Invalid macro payload: {exc}") from exc

    @classmethod
    def from_json(cls, raw: str) -> Macro:
        """Deserialize a Macro from a JSON string."""
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise MacroError(f"Malformed macro JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise MacroError("Macro JSON root must be an object")
        return cls.from_dict(payload)


class MacroRecorder:
    """Stateful recorder capturing commands into a Macro."""

    def __init__(self) -> None:
        self._active_name: str | None = None
        self._description: str = ""
        self._tags: set[str] = set()
        self._steps: list[MacroStep] = []

    @property
    def is_recording(self) -> bool:
        """Return True while a recording session is active."""
        return self._active_name is not None

    def start(self, name: str, *, description: str = "", tags: set[str] | None = None) -> None:
        """Begin recording a new macro."""
        if self.is_recording:
            raise MacroError(f"Already recording macro '{self._active_name}'")
        clean = name.strip()
        if not clean:
            raise MacroError("Macro name cannot be empty")
        self._active_name = clean
        self._description = description
        self._tags = set(tags) if tags else set()
        self._steps = []

    def record(
        self,
        command: str,
        *,
        delay_ms: int = 0,
        note: str = "",
        continue_on_error: bool = False,
    ) -> MacroStep:
        """Append a command step to the active recording."""
        if not self.is_recording:
            raise MacroError("No active macro recording session")
        step = MacroStep(
            command=command.strip(),
            delay_ms=delay_ms,
            note=note,
            continue_on_error=continue_on_error,
        )
        self._steps.append(step)
        return step

    def stop(self) -> Macro:
        """Finalize and return the recorded Macro."""
        if not self.is_recording or self._active_name is None:
            raise MacroError("No active macro recording session to stop")
        name = self._active_name
        description = self._description
        tags = frozenset(self._tags)
        steps = tuple(self._steps)
        self.cancel()
        return Macro(name=name, steps=steps, description=description, tags=tags)

    def cancel(self) -> None:
        """Discard the active recording session."""
        self._active_name = None
        self._description = ""
        self._tags = set()
        self._steps = []


class MacroStore:
    """In-memory and JSON-directory persistence store for macros."""

    def __init__(self) -> None:
        self._macros: dict[str, Macro] = {}

    def save(self, macro: Macro, directory: Path | str | None = None) -> Path | None:
        """Store a macro in memory and optionally write it as `<name>.json`."""
        self._macros[macro.name] = macro
        if directory is None:
            return None
        target_dir = Path(directory)
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / f"{macro.name}.json"
        path.write_text(macro.to_json(), encoding="utf-8")
        return path

    def get(self, name: str) -> Macro:
        """Retrieve a stored macro by name."""
        macro = self._macros.get(name)
        if macro is None:
            raise MacroError(f"Macro '{name}' not found")
        return macro

    def load_file(self, path: Path | str) -> Macro:
        """Load a macro from disk and register it in memory."""
        macro = Macro.from_json(Path(path).read_text(encoding="utf-8"))
        self._macros[macro.name] = macro
        return macro

    def list_macros(self) -> list[Macro]:
        """Return all stored macros sorted by name."""
        return [self._macros[k] for k in sorted(self._macros)]
