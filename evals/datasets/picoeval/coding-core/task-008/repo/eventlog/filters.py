from .history import Event

def by_kind(events: list[Event], kind: str) -> list[Event]:
    return [event for event in events if event.kind == kind]
