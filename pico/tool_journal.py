"""Append-only idempotency journal for model-issued tool calls."""

import json
from pathlib import Path
from typing import Any


class ToolCallJournal:
    """Persist terminal tool results by provider response/call identity.

    This is intentionally an at-most-once guard for a single Pico run, not a claim of
    distributed exactly-once execution.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._items: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                key = str(item.get("key", ""))
                if key:
                    self._items[key] = item

    @staticmethod
    def key(response_id: str | None, call_id: str | None) -> str | None:
        call_id = str(call_id or "").strip()
        if not call_id:
            return None
        return f"{str(response_id or 'unknown-response')}:{call_id}"

    def get(self, response_id: str | None, call_id: str | None) -> dict[str, Any] | None:
        key = self.key(response_id, call_id)
        if key is None:
            return None
        item = self._items.get(key)
        return dict(item) if item else None

    def store(
        self,
        response_id: str | None,
        call_id: str | None,
        *,
        name: str,
        args: dict,
        content: str,
        metadata: dict,
    ) -> None:
        key = self.key(response_id, call_id)
        if key is None or key in self._items:
            return
        item = {
            "key": key,
            "response_id": response_id,
            "call_id": call_id,
            "name": name,
            "args": args,
            "content": content,
            "metadata": metadata,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, sort_keys=True, ensure_ascii=True))
            handle.write("\n")
            handle.flush()
        self._items[key] = item
