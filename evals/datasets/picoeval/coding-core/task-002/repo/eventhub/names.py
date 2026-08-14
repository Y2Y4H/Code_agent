from __future__ import annotations


def canonical_event_name(name: str) -> str:
    """Normalize an event name for case-insensitive matching."""
    if not isinstance(name, str):
        raise TypeError("event name must be a string")
    parts = [part.strip().casefold() for part in name.strip().split(".")]
    if not parts or any(not part for part in parts):
        raise ValueError("event name must contain non-empty dot-separated parts")
    return ".".join(parts)
