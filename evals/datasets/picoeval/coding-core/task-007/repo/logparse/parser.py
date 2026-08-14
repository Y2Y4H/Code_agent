from __future__ import annotations

def parse_line(line: str) -> dict[str, str]:
    """Parse a whitespace-delimited key=value log line."""
    result: dict[str, str] = {}
    for token in line.strip().split():
        key, sep, value = token.partition("=")
        if not sep or not key:
            continue
        result[key] = value
    return result
