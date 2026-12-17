"""Shared bounded L1 cache and in-process query coalescing."""
from collections.abc import Callable
from threading import Lock
from time import monotonic
from typing import Generic, NamedTuple, TypeVar


_CachedResult = TypeVar("_CachedResult")


class _Entry(NamedTuple, Generic[_CachedResult]):
    expires_at: float
    created_at: float
    value: _CachedResult


class QueryResults(Generic[_CachedResult]):
    """Bounded result storage. Callers choose when to start the TTL and how to serialize reads."""

    def __init__(self, *, limit: int = 128) -> None:
        self._limit = limit
        self._entries: dict[tuple, _Entry[_CachedResult]] = {}
        self._lock = Lock()

    def get(self, key: tuple) -> _Entry[_CachedResult] | None:
        with self._lock:
            return self._entries.get(key)

    def put(self, key: tuple, result: _CachedResult, *, ttl: float, now: float) -> None:
        with self._lock:
            self._entries = {k: v for k, v in self._entries.items() if v.expires_at > now}
            self._entries[key] = _Entry(now + ttl, now, result)
            while len(self._entries) > self._limit:
                self._entries.pop(next(iter(self._entries)))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class QueryCache(QueryResults[_CachedResult]):
    """Coalesce queries without holding the publication lock during source reads."""

    def __init__(self, *, limit: int = 128) -> None:
        super().__init__(limit=limit)
        self._query_locks = [Lock() for _ in range(32)]

    def read(
        self, key: tuple, loader: Callable[[], _CachedResult], *, ttl: float, force: bool = False
    ) -> _CachedResult:
        if ttl <= 0:
            return loader()
        requested_at = monotonic()
        cached = self.get(key)
        if not force and cached and cached.expires_at > requested_at:
            return cached.value
        return self._read_locked(key, loader, ttl, force, requested_at)

    def read_serialized(
        self, key: tuple, loader: Callable[[], _CachedResult], *, ttl: float, force: bool = False
    ) -> _CachedResult:
        """Wait for any refresh before reading. Each explicit refresh must run its own query."""
        if ttl <= 0:
            return loader()
        return self._read_locked(key, loader, ttl, force, None)

    def _read_locked(
        self, key: tuple, loader: Callable[[], _CachedResult], ttl: float, force: bool, requested_at: float | None,
    ) -> _CachedResult:
        query_lock = self._query_locks[hash(key) % len(self._query_locks)]
        with query_lock:
            now = monotonic()
            cached = self.get(key)
            if cached is not None and (
                (not force and cached.expires_at > now) or (requested_at is not None and cached.created_at >= requested_at)
            ):
                return cached.value
            result = loader()
            self.put(key, result, ttl=ttl, now=monotonic())
            return result
