from __future__ import annotations

from dataclasses import dataclass

@dataclass(frozen=True)
class Event:
    entity_id: str
    kind: str
    payload: dict

def coalesce_events(events: list[Event]) -> list[Event]:
    """Keep the latest event for each entity/kind pair."""
    latest: dict[tuple[str, str], Event] = {}
    order: list[tuple[str, str]] = []
    for event in events:
        key = (event.entity_id, event.kind)
        if key not in latest:
            order.append(key)
        latest[key] = event
    return [latest[key] for key in order]
