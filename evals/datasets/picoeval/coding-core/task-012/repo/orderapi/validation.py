ALLOWED_STATUSES = {"pending", "paid", "cancelled"}

def validate_patch(body: dict) -> dict:
    unknown = set(body) - {"status"}
    if unknown:
        raise ValueError("unknown fields")
    if "status" in body and body["status"] not in ALLOWED_STATUSES:
        raise ValueError("invalid status")
    return dict(body)
