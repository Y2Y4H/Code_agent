from __future__ import annotations

def retry_schedule(
    attempts: int,
    *,
    base_delay: float = 0.25,
    multiplier: float = 2.0,
    max_delay: float = 5.0,
) -> list[float]:
    """Return delays to wait before each retry attempt."""
    if attempts < 0:
        raise ValueError("attempts must be non-negative")
    if base_delay <= 0 or multiplier < 1 or max_delay <= 0:
        raise ValueError("invalid retry policy")
    if base_delay > max_delay:
        raise ValueError("base_delay cannot exceed max_delay")

    result: list[float] = []
    delay = base_delay * multiplier
    for _ in range(attempts):
        result.append(min(delay, max_delay))
        delay *= multiplier
    return result
