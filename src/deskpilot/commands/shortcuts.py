"""Hotkey chord normalization, validation, and command binding manager."""

from __future__ import annotations

from dataclasses import dataclass, field

from deskpilot.core.exceptions import ValidationError

_MODIFIER_ALIASES: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctl": "ctrl",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "shift": "shift",
    "meta": "meta",
    "cmd": "meta",
    "command": "meta",
    "super": "meta",
    "win": "meta",
}

_MODIFIER_ORDER: dict[str, int] = {"ctrl": 0, "alt": 1, "shift": 2, "meta": 3}

_KEY_ALIASES: dict[str, str] = {
    "esc": "escape",
    "escape": "escape",
    "ret": "enter",
    "return": "enter",
    "enter": "enter",
    "spacebar": "space",
    "space": "space",
    "del": "delete",
    "delete": "delete",
    "bs": "backspace",
    "backspace": "backspace",
    "tab": "tab",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "pgup": "pageup",
    "pageup": "pageup",
    "pgdn": "pagedown",
    "pagedown": "pagedown",
}

_VALID_SPECIAL_KEYS = frozenset(_KEY_ALIASES.values()) | frozenset(f"f{i}" for i in range(1, 25))


@dataclass(frozen=True, slots=True)
class KeyChord:
    """Canonical representation of a keyboard shortcut chord."""

    modifiers: tuple[str, ...]
    key: str

    def format(self, *, platform: str = "generic") -> str:
        """Render the chord into a canonical or platform-friendly string."""
        labels: list[str] = []
        for mod in self.modifiers:
            if platform == "macos":
                labels.append({"ctrl": "Ctrl", "alt": "Option", "shift": "Shift", "meta": "Cmd"}[mod])
            elif platform == "windows":
                labels.append({"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "meta": "Win"}[mod])
            else:
                labels.append(mod.capitalize())
        key_label = self.key.upper() if len(self.key) == 1 or self.key.startswith("f") else self.key.capitalize()
        labels.append(key_label)
        return "+".join(labels)

    def canonical_key(self) -> str:
        """Return a stable lowercase lookup key for conflict detection."""
        return "+".join([*self.modifiers, self.key])

    def __str__(self) -> str:
        return self.format()


def parse_chord(raw: str) -> KeyChord:
    """Parse a shortcut string such as 'Ctrl+Shift+P' into a KeyChord."""
    if not raw or not raw.strip():
        raise ValidationError("Shortcut chord cannot be empty")

    parts = [p.strip().lower() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ValidationError(f"Invalid shortcut chord: {raw!r}")

    modifiers: set[str] = set()
    keys: list[str] = []
    for part in parts:
        if part in _MODIFIER_ALIASES:
            modifiers.add(_MODIFIER_ALIASES[part])
        elif part in _KEY_ALIASES:
            keys.append(_KEY_ALIASES[part])
        elif len(part) == 1 and part.isalnum():
            keys.append(part)
        elif part in _VALID_SPECIAL_KEYS:
            keys.append(part)
        else:
            raise ValidationError(f"Unknown key token {part!r} in chord {raw!r}")

    if len(keys) != 1:
        raise ValidationError(f"Shortcut chord must contain exactly one primary key: {raw!r}")

    ordered_mods = tuple(sorted(modifiers, key=lambda m: _MODIFIER_ORDER[m]))
    return KeyChord(modifiers=ordered_mods, key=keys[0])


@dataclass(frozen=True, slots=True)
class ShortcutBinding:
    """Associates a KeyChord with a DeskPilot command string and context scope."""

    chord: KeyChord
    command: str
    description: str = ""
    scope: str = "global"
    tags: frozenset[str] = field(default_factory=frozenset)


class ShortcutMapper:
    """Manages keyboard shortcut bindings with scoped conflict detection."""

    def __init__(self) -> None:
        self._bindings: dict[tuple[str, str], ShortcutBinding] = {}

    def bind(
        self,
        chord_text: str,
        command: str,
        *,
        description: str = "",
        scope: str = "global",
        tags: set[str] | frozenset[str] | None = None,
        overwrite: bool = False,
    ) -> ShortcutBinding:
        """Bind a shortcut chord to a command within a scope."""
        clean_cmd = command.strip()
        if not clean_cmd:
            raise ValidationError("Shortcut command cannot be empty")
        chord = parse_chord(chord_text)
        lookup = (scope.lower(), chord.canonical_key())
        if lookup in self._bindings and not overwrite:
            existing = self._bindings[lookup]
            raise ValidationError(
                f"Shortcut '{chord}' in scope '{scope}' conflicts with command '{existing.command}'",
                context={"chord": str(chord), "scope": scope, "existing_command": existing.command},
            )
        binding = ShortcutBinding(
            chord=chord,
            command=clean_cmd,
            description=description,
            scope=scope.lower(),
            tags=frozenset(tags) if tags else frozenset(),
        )
        self._bindings[lookup] = binding
        return binding

    def unbind(self, chord_text: str, *, scope: str = "global") -> bool:
        """Remove a binding; return True if one existed."""
        chord = parse_chord(chord_text)
        return self._bindings.pop((scope.lower(), chord.canonical_key()), None) is not None

    def resolve(self, chord_text: str, *, scope: str = "global") -> ShortcutBinding | None:
        """Resolve a chord checking the requested scope first, then 'global'."""
        chord = parse_chord(chord_text)
        key = chord.canonical_key()
        target_scope = scope.lower()
        if (target_scope, key) in self._bindings:
            return self._bindings[(target_scope, key)]
        if target_scope != "global":
            return self._bindings.get(("global", key))
        return None

    def find_by_command(self, command: str) -> list[ShortcutBinding]:
        """Return all shortcut bindings mapped to a given command."""
        return [b for b in self._bindings.values() if b.command == command]

    def list_bindings(self, *, scope: str | None = None) -> list[ShortcutBinding]:
        """List registered bindings sorted by scope and canonical chord."""
        items = list(self._bindings.values())
        if scope is not None:
            target = scope.lower()
            items = [b for b in items if b.scope == target]
        items.sort(key=lambda b: (b.scope, b.chord.canonical_key()))
        return items

    def export_cheatsheet(self, *, platform: str = "generic") -> list[dict[str, str]]:
        """Export bindings as display-ready rows for help overlays."""
        return [
            {
                "shortcut": b.chord.format(platform=platform),
                "command": b.command,
                "description": b.description,
                "scope": b.scope,
            }
            for b in self.list_bindings()
        ]
