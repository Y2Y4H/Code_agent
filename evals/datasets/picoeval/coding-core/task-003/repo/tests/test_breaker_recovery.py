import pytest

from resilience import CircuitBreaker, CircuitOpenError, ManualClock


def fail():
    raise RuntimeError("boom")


def open_breaker(breaker: CircuitBreaker) -> None:
    for _ in range(breaker.failure_threshold):
        with pytest.raises(RuntimeError):
            breaker.call(fail)


def test_successful_probe_resets_failure_history():
    clock = ManualClock()
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout=5, clock=clock)
    open_breaker(breaker)

    clock.advance(5)
    assert breaker.state.value == "half-open"
    assert breaker.call(lambda: "recovered") == "recovered"
    assert breaker.state.value == "closed"
    assert breaker.failure_count == 0

    with pytest.raises(RuntimeError):
        breaker.call(fail)
    assert breaker.state.value == "closed"


def test_failed_probe_starts_a_fresh_cooldown():
    clock = ManualClock()
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=5, clock=clock)
    open_breaker(breaker)

    clock.advance(5)
    with pytest.raises(RuntimeError):
        breaker.call(fail)
    assert breaker.state.value == "open"

    clock.advance(4.9)
    with pytest.raises(CircuitOpenError):
        breaker.call(lambda: "too soon")

    clock.advance(0.1)
    assert breaker.call(lambda: "ready") == "ready"


def test_probe_is_not_allowed_before_boundary():
    clock = ManualClock()
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=3, clock=clock)
    open_breaker(breaker)

    clock.advance(2.999)
    with pytest.raises(CircuitOpenError):
        breaker.call(lambda: "not yet")

    clock.advance(0.001)
    assert breaker.call(lambda: "now") == "now"
