from __future__ import annotations


def normalize_spaces(text: str) -> str:
    """Collapse arbitrary whitespace to single spaces."""
    return " ".join(text.split())
