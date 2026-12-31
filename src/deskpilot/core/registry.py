"""Plugin registry and lightweight dependency injection container."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Generic, TypeVar

from deskpilot.core.exceptions import PluginError, PluginNotFoundError

T = TypeVar("T")


class Lifetime(str, Enum):
    """Lifecycle scope for dependency container registrations."""

    SINGLETON = "singleton"
    TRANSIENT = "transient"
    SCOPED = "scoped"


@dataclass(frozen=True, slots=True)
class PluginDescriptor:
    """Metadata describing a registered plugin."""

    name: str
    version: str = "1.0.0"
    description: str = ""
    tags: frozenset[str] = field(default_factory=frozenset)
    priority: int = 100
    enabled: bool = True


@dataclass(slots=True)
class _PluginEntry(Generic[T]):
    descriptor: PluginDescriptor
    item: T


class PluginRegistry(Generic[T]):
    """Thread-safe typed registry for plugins, tools, or command handlers."""

    def __init__(self, namespace: str) -> None:
        self.namespace = namespace
        self._lock = threading.RLock()
        self._entries: dict[str, _PluginEntry[T]] = {}

    def register(
        self,
        name: str,
        item: T,
        *,
        version: str = "1.0.0",
        description: str = "",
        tags: set[str] | frozenset[str] | None = None,
        priority: int = 100,
        enabled: bool = True,
        replace: bool = False,
    ) -> PluginDescriptor:
        """Register a named plugin and return its descriptor."""
        clean = name.strip()
        if not clean:
            raise PluginError(f"Plugin name in '{self.namespace}' cannot be empty")
        descriptor = PluginDescriptor(
            name=clean,
            version=version,
            description=description,
            tags=frozenset(tags) if tags else frozenset(),
            priority=priority,
            enabled=enabled,
        )
        with self._lock:
            if clean in self._entries and not replace:
                raise PluginError(
                    f"Plugin '{clean}' is already registered in '{self.namespace}'",
                    context={"namespace": self.namespace, "plugin": clean},
                )
            self._entries[clean] = _PluginEntry(descriptor=descriptor, item=item)
        return descriptor

    def unregister(self, name: str) -> T:
        """Remove and return a registered plugin."""
        with self._lock:
            entry = self._entries.pop(name, None)
        if entry is None:
            raise PluginNotFoundError(f"Plugin '{name}' not found in '{self.namespace}'")
        return entry.item

    def get(self, name: str, *, include_disabled: bool = False) -> T:
        """Look up a plugin by name."""
        with self._lock:
            entry = self._entries.get(name)
        if entry is None:
            raise PluginNotFoundError(f"Plugin '{name}' not found in '{self.namespace}'")
        if not entry.descriptor.enabled and not include_disabled:
            raise PluginError(f"Plugin '{name}' in '{self.namespace}' is disabled")
        return entry.item

    def descriptor(self, name: str) -> PluginDescriptor:
        """Return metadata descriptor for a plugin."""
        with self._lock:
            entry = self._entries.get(name)
        if entry is None:
            raise PluginNotFoundError(f"Plugin '{name}' not found in '{self.namespace}'")
        return entry.descriptor

    def list_descriptors(
        self,
        *,
        tag: str | None = None,
        only_enabled: bool = True,
    ) -> list[PluginDescriptor]:
        """Return plugin descriptors ordered by priority then name."""
        with self._lock:
            entries = list(self._entries.values())
        result = [
            e.descriptor
            for e in entries
            if (not only_enabled or e.descriptor.enabled) and (tag is None or tag in e.descriptor.tags)
        ]
        result.sort(key=lambda d: (d.priority, d.name))
        return result

    def items(self, *, only_enabled: bool = True) -> list[tuple[str, T]]:
        """Return (name, plugin) pairs sorted by priority then name."""
        with self._lock:
            entries = list(self._entries.values())
        filtered = [e for e in entries if not only_enabled or e.descriptor.enabled]
        filtered.sort(key=lambda e: (e.descriptor.priority, e.descriptor.name))
        return [(e.descriptor.name, e.item) for e in filtered]

    def __contains__(self, name: object) -> bool:
        with self._lock:
            return isinstance(name, str) and name in self._entries

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


@dataclass(slots=True)
class _Binding:
    factory: Callable[[Container], Any]
    lifetime: Lifetime


class Container:
    """Simple dependency injection container with cycle detection."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._bindings: dict[Any, _Binding] = {}
        self._singletons: dict[Any, Any] = {}
        self._local = threading.local()

    def _resolving(self) -> list[Any]:
        stack: list[Any] | None = getattr(self._local, "resolving", None)
        if stack is None:
            stack = []
            self._local.resolving = stack
        return stack

    def register_instance(self, key: Any, instance: Any, *, replace: bool = False) -> None:
        """Bind a pre-constructed singleton instance."""
        with self._lock:
            if key in self._bindings and not replace:
                raise PluginError(f"Service {key!r} is already registered")
            self._bindings[key] = _Binding(factory=lambda _: instance, lifetime=Lifetime.SINGLETON)
            self._singletons[key] = instance

    def register_factory(
        self,
        key: Any,
        factory: Callable[[Container], Any],
        *,
        lifetime: Lifetime = Lifetime.SINGLETON,
        replace: bool = False,
    ) -> None:
        """Bind a factory callable with a specified lifetime."""
        with self._lock:
            if key in self._bindings and not replace:
                raise PluginError(f"Service {key!r} is already registered")
            self._bindings[key] = _Binding(factory=factory, lifetime=lifetime)
            self._singletons.pop(key, None)

    def resolve(self, key: Any) -> Any:
        """Resolve a registered dependency by key or type."""
        with self._lock:
            binding = self._bindings.get(key)
            if binding is None:
                raise PluginNotFoundError(f"Service {key!r} is not registered")
            if binding.lifetime == Lifetime.SINGLETON and key in self._singletons:
                return self._singletons[key]

        scope: dict[Any, Any] | None = getattr(self._local, "scope", None)
        if binding.lifetime == Lifetime.SCOPED:
            if scope is None:
                raise PluginError(f"Cannot resolve scoped service {key!r} outside an active scope")
            if key in scope:
                return scope[key]

        stack = self._resolving()
        if key in stack:
            cycle = " -> ".join(repr(k) for k in [*stack, key])
            raise PluginError(f"Circular dependency detected: {cycle}")

        stack.append(key)
        try:
            instance = binding.factory(self)
        finally:
            stack.pop()

        if binding.lifetime == Lifetime.SINGLETON:
            with self._lock:
                self._singletons[key] = instance
        elif binding.lifetime == Lifetime.SCOPED and scope is not None:
            scope[key] = instance
        return instance

    @contextmanager
    def scope(self) -> Iterator[Container]:
        """Enter a thread-local scope for SCOPED service instances."""
        previous: dict[Any, Any] | None = getattr(self._local, "scope", None)
        self._local.scope = {}
        try:
            yield self
        finally:
            self._local.scope = previous

    def is_registered(self, key: Any) -> bool:
        """Return True if a binding exists for the given key."""
        with self._lock:
            return key in self._bindings
