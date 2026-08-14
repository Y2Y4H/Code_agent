from __future__ import annotations

from collections.abc import Mapping

from .names import canonical_event_name
from .registry import Handler, Registry


class Dispatcher:
    def __init__(
        self,
        registry: Registry | None = None,
        configured: Mapping[str, Handler] | None = None,
    ) -> None:
        self.registry = registry or Registry()
        self.configured = dict(configured or {})

    def publish(self, event_name: str, payload: object) -> int:
        """Deliver *payload* and return the number of invoked handlers."""
        key = canonical_event_name(event_name)
        handlers = list(self.registry.handlers_for(key))
        configured_handler = self.configured.get(key)
        if configured_handler is not None:
            handlers.append(configured_handler)

        for handler in handlers:
            handler(payload)
        return len(handlers)
