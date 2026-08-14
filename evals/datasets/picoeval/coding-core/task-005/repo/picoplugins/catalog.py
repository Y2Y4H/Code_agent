from __future__ import annotations

from collections.abc import Callable
from .names import normalize_name

class Catalog:
    def __init__(self) -> None:
        self._entries: dict[str, Callable] = {}
        self._aliases: dict[str, str] = {}

    def register(self, name: str, handler: Callable, *, aliases: tuple[str, ...] = ()) -> None:
        canonical = normalize_name(name)
        if canonical in self._entries:
            raise ValueError(f"duplicate plugin: {name}")
        self._entries[canonical] = handler

        for alias in aliases:
            if alias in self._aliases or alias in self._entries:
                raise ValueError(f"duplicate alias: {alias}")
            self._aliases[normalize_name(alias)] = name

    def entries(self) -> dict[str, Callable]:
        return dict(self._entries)

    def aliases(self) -> dict[str, str]:
        return dict(self._aliases)
