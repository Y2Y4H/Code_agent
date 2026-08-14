def parse_etag(value: str) -> int:
    value = value.strip()
    if value.startswith('W/"') and value.endswith('"'):
        value = value[3:-1]
    elif value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if not value.isdigit():
        raise ValueError("invalid ETag")
    return int(value)

def format_etag(version: int) -> str:
    return f'"{version}"'
