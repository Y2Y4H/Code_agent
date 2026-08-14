from __future__ import annotations

from collections.abc import Callable

from .names import canonical_event_name

Handler = Callable[[object], None]


class Registry:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = {}

    def register(self, event_name: str, handler: Handler) -> None:
        # Registration accepts the same event-name syntax as publishing.
        self._handlers.setdefault(event_name, []).append(handler)

    def handlers_for(self, event_name: str) -> tuple[Handler, ...]:
        key = canonical_event_name(event_name)
        return tuple(self._handlers.get(key, ()))
