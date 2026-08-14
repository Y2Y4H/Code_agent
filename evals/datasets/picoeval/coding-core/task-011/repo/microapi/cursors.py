import base64

def encode_cursor(index: int) -> str:
    raw = str(index).encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii")

def decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        return int(raw.decode("ascii"))
    except Exception as exc:
        raise ValueError("invalid cursor") from exc
