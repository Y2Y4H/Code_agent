from __future__ import annotations

from .cursors import decode_cursor, encode_cursor

def list_page(items: list[dict], *, limit: int = 2, cursor: str | None = None) -> dict:
    if limit <= 0:
        raise ValueError("limit must be positive")

    start = 0 if cursor is None else decode_cursor(cursor)
    if start < 0 or start > len(items):
        raise ValueError("cursor out of range")

    end = min(start + limit, len(items))
    page = items[start:end]
    next_cursor = encode_cursor(end) if len(page) == limit else None
    return {"items": page, "next_cursor": next_cursor}
