from __future__ import annotations

from .whitespace import normalize_spaces


def compact_summary(text: str, max_chars: int, suffix: str = "...") -> str:
    """Return a compact single-line summary no longer than *max_chars*.

    Existing short text is returned after whitespace normalization. When
    truncation is required, the function prefers to stop at a whole-word
    boundary and appends *suffix*. If the limit is too small for the full
    suffix, the suffix itself is clipped to fit.
    """
    if max_chars < 0:
        raise ValueError("max_chars must be non-negative")

    normalized = normalize_spaces(text)
    if len(normalized) <= max_chars:
        return normalized
    if max_chars == 0:
        return ""
    if len(suffix) >= max_chars:
        return suffix[:max_chars]

    budget = max_chars - len(suffix)
    candidate = normalized[:budget].rstrip()

    if budget < len(normalized) and not normalized[budget].isspace():
        whole_words, separator, _ = candidate.rpartition(" ")
        if separator:
            candidate = whole_words

    return candidate.rstrip() + suffix
