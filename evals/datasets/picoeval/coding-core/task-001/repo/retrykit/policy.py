from dataclasses import dataclass

@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    base_delay: float = 0.25
    multiplier: float = 2.0
    max_delay: float = 5.0

    def validate(self) -> None:
        if self.attempts < 0:
            raise ValueError("attempts must be non-negative")
        if self.base_delay <= 0:
            raise ValueError("base_delay must be positive")
