from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")

@dataclass(frozen=True)
class _Entry(Generic[T]):
    value: T
    expires_at: float

class TTLCache(Generic[T]):
    def __init__(self, maxsize: int = 128):
        if maxsize <= 0:
            raise ValueError("maxsize must be positive")
        self.maxsize = maxsize
        self._entries: OrderedDict[str, _Entry[T]] = OrderedDict()

    def set(self, key: str, value: T, *, ttl: float, now: float) -> None:
        if ttl <= 0:
            raise ValueError("ttl must be positive")
        entry = _Entry(value=value, expires_at=now + ttl)
        if key in self._entries:
            self._entries[key] = entry
            return

        self._entries[key] = entry
        if len(self._entries) > self.maxsize:
            self._entries.popitem(last=False)

    def get(self, key: str, *, now: float) -> T | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if now >= entry.expires_at:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return entry.value

    def peek(self, key: str, *, now: float) -> T | None:
        entry = self._entries.get(key)
        if entry is None or now >= entry.expires_at:
            return None
        return entry.value

    def __len__(self) -> int:
        return len(self._entries)
