from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from .state import BreakerState

T = TypeVar("T")


class CircuitOpenError(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        if recovery_timeout < 0:
            raise ValueError("recovery_timeout must be non-negative")

        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self._clock = clock
        self._state = BreakerState.CLOSED
        self._failure_count = 0
        self._opened_at: float | None = None
        self._probe_in_flight = False

    @property
    def state(self) -> BreakerState:
        if self._state is BreakerState.OPEN and self._cooldown_elapsed():
            return BreakerState.HALF_OPEN
        return self._state

    @property
    def failure_count(self) -> int:
        return self._failure_count

    def call(self, func: Callable[..., T], *args: object, **kwargs: object) -> T:
        self._before_call()
        try:
            result = func(*args, **kwargs)
        except Exception:
            self._record_failure()
            raise
        else:
            self._record_success()
            return result

    def _before_call(self) -> None:
        if self._state is BreakerState.OPEN:
            if not self._cooldown_elapsed():
                raise CircuitOpenError("circuit breaker is open")
            self._state = BreakerState.HALF_OPEN
            self._failure_count = 0

        if self._state is BreakerState.HALF_OPEN:
            if self._probe_in_flight:
                raise CircuitOpenError("recovery probe already in progress")
            self._probe_in_flight = True

    def _record_success(self) -> None:
        if self._state is BreakerState.HALF_OPEN:
            self._state = BreakerState.CLOSED
            self._probe_in_flight = False
            self._opened_at = None
            self._failure_count = 0
            return

        self._failure_count = 0

    def _record_failure(self) -> None:
        if self._state is BreakerState.HALF_OPEN:
            self._state = BreakerState.OPEN
            self._probe_in_flight = False
            self._opened_at = self._clock()
            return

        self._failure_count += 1
        if self._failure_count >= self.failure_threshold:
            self._state = BreakerState.OPEN
            self._opened_at = self._clock()

    def _cooldown_elapsed(self) -> bool:
        if self._opened_at is None:
            return False
        return (self._clock() - self._opened_at) >= self.recovery_timeout
