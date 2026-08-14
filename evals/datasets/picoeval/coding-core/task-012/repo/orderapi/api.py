from __future__ import annotations

from .errors import PreconditionRequired, VersionConflict
from .validation import validate_patch

def patch_order(store, order_id: str, body: dict, headers: dict[str, str]) -> dict:
    try:
        changes = validate_patch(body)
    except ValueError as exc:
        return {"status": 400, "body": {"error": str(exc)}, "headers": {}}

    raw = headers.get("If-Match")
    if raw is None:
        return {"status": 428, "body": {"error": "If-Match required"}, "headers": {}}

    try:
        expected_version = int(raw)
    except ValueError:
        return {"status": 400, "body": {"error": "invalid If-Match"}, "headers": {}}

    try:
        order = store.update(order_id, changes, expected_version=expected_version)
    except KeyError:
        return {"status": 404, "body": {"error": "not found"}, "headers": {}}
    except VersionConflict:
        return {"status": 412, "body": {"error": "version conflict"}, "headers": {}}

    return {
        "status": 200,
        "body": order.to_dict(),
        "headers": {"ETag": str(order.version)},
    }
