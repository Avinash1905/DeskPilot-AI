"""Thread-safe LRU/TTL cache and deterministic content hashing utilities."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

K = TypeVar("K")
V = TypeVar("V")


@dataclass(frozen=True, slots=True)
class CacheStats:
    """Operational statistics for an LRUTTLCache instance."""

    size: int
    capacity: int
    hits: int
    misses: int
    evictions: int
    expirations: int

    @property
    def hit_rate(self) -> float:
        """Return ratio of hits to total lookups in [0.0, 1.0]."""
        total = self.hits + self.misses
        return self.hits / total if total > 0 else 0.0


@dataclass(slots=True)
class _CacheEntry(Generic[V]):
    value: V
    expires_at: float | None


class LRUTTLCache(Generic[K, V]):
    """Bounded LRU cache with optional per-entry TTL expiration."""

    def __init__(
        self,
        capacity: int = 256,
        *,
        default_ttl_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if default_ttl_seconds is not None and default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be positive when set")

        self.capacity = capacity
        self.default_ttl_seconds = default_ttl_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self._store: OrderedDict[K, _CacheEntry[V]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expirations = 0

    def _is_expired(self, entry: _CacheEntry[V], now: float) -> bool:
        return entry.expires_at is not None and now >= entry.expires_at

    def get(self, key: K, default: V | None = None) -> V | None:
        """Retrieve a cached value, refreshing LRU position if valid."""
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self._misses += 1
                return default
            if self._is_expired(entry, now):
                del self._store[key]
                self._expirations += 1
                self._misses += 1
                return default
            self._store.move_to_end(key)
            self._hits += 1
            return entry.value

    def set(self, key: K, value: V, *, ttl_seconds: float | None = None) -> None:
        """Insert or update a cached value with an optional TTL override."""
        effective_ttl = self.default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if effective_ttl is not None and effective_ttl <= 0:
            raise ValueError("ttl_seconds must be positive")
        expires_at = self._clock() + effective_ttl if effective_ttl is not None else None
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
                self._store[key] = _CacheEntry(value=value, expires_at=expires_at)
                return
            while len(self._store) >= self.capacity:
                self._store.popitem(last=False)
                self._evictions += 1
            self._store[key] = _CacheEntry(value=value, expires_at=expires_at)

    def get_or_compute(
        self,
        key: K,
        factory: Callable[[], V],
        *,
        ttl_seconds: float | None = None,
    ) -> V:
        """Return cached value or compute, store, and return it on a miss."""
        sentinel = object()
        existing = self.get(key, default=sentinel)  # type: ignore[arg-type]
        if existing is not sentinel:
            return existing  # type: ignore[return-value]
        computed = factory()
        self.set(key, computed, ttl_seconds=ttl_seconds)
        return computed

    def delete(self, key: K) -> bool:
        """Remove a key from the cache; return True if present."""
        with self._lock:
            return self._store.pop(key, None) is not None

    def prune_expired(self) -> int:
        """Remove all expired entries and return the count pruned."""
        now = self._clock()
        with self._lock:
            expired_keys = [k for k, entry in self._store.items() if self._is_expired(entry, now)]
            for key in expired_keys:
                del self._store[key]
            self._expirations += len(expired_keys)
            return len(expired_keys)

    def clear(self) -> None:
        """Evict all entries from the cache."""
        with self._lock:
            self._store.clear()

    def stats(self) -> CacheStats:
        """Return current cache utilization and hit/miss counters."""
        with self._lock:
            return CacheStats(
                size=len(self._store),
                capacity=self.capacity,
                hits=self._hits,
                misses=self._misses,
                evictions=self._evictions,
                expirations=self._expirations,
            )

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)

    def __contains__(self, key: object) -> bool:
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)  # type: ignore[arg-type]
            if entry is None:
                return False
            if self._is_expired(entry, now):
                del self._store[key]  # type: ignore[arg-type]
                self._expirations += 1
                return False
            return True


def hash_bytes(data: bytes, algorithm: str = "sha256") -> str:
    """Return the hex digest of raw bytes using the selected hashlib algorithm."""
    digest = hashlib.new(algorithm)
    digest.update(data)
    return digest.hexdigest()


def hash_text(text: str, algorithm: str = "sha256", encoding: str = "utf-8") -> str:
    """Return the hex digest of a Unicode string."""
    return hash_bytes(text.encode(encoding), algorithm=algorithm)


def hash_json(payload: Any, algorithm: str = "sha256") -> str:
    """Return a canonical content hash for a JSON-serializable object."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hash_text(canonical, algorithm=algorithm)


def hash_file(path: Path | str, algorithm: str = "sha256", chunk_size: int = 65536) -> str:
    """Stream-hash a file from disk without loading it entirely into memory."""
    target = Path(path)
    digest = hashlib.new(algorithm)
    with target.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()
