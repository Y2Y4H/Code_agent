from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BreakerPolicy:
    failure_threshold: int = 3
    recovery_timeout: float = 30.0
