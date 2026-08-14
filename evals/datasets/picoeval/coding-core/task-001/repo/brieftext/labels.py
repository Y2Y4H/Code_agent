from __future__ import annotations

from .whitespace import normalize_spaces


def clean_label(text: str) -> str:
    """Normalize a label and remove a trailing colon."""
    value = normalize_spaces(text)
    return value[:-1].rstrip() if value.endswith(":") else value
