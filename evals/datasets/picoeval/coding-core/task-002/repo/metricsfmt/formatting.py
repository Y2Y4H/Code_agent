from __future__ import annotations

UNITS = ("B", "KiB", "MiB", "GiB", "TiB")

def human_bytes(size: int, *, precision: int = 1) -> str:
    if size < 0:
        raise ValueError("size must be non-negative")
    if precision < 0:
        raise ValueError("precision must be non-negative")

    value = float(size)
    unit_index = 0
    while value > 1024 and unit_index < len(UNITS) - 1:
        value /= 1024
        unit_index += 1

    if unit_index == 0:
        return f"{int(value)} {UNITS[unit_index]}"
    return f"{value:.{precision}f} {UNITS[unit_index]}"

def percentage(part: int, whole: int) -> str:
    if whole <= 0:
        raise ValueError("whole must be positive")
    return f"{(part / whole) * 100:.1f}%"
