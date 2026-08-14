from __future__ import annotations

from collections.abc import Callable, Mapping

Handler = Callable[[object], None]


def subscriptions_from_config(
    config: Mapping[str, str],
    handlers: Mapping[str, Handler],
) -> dict[str, Handler]:
    """Resolve ``event name -> handler name`` configuration entries."""
    resolved: dict[str, Handler] = {}
    for event_name, handler_name in config.items():
        if handler_name not in handlers:
            raise KeyError(f"unknown handler: {handler_name}")
        resolved[event_name] = handlers[handler_name]
    return resolved
