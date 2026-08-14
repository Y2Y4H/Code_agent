import pytest

from resilience import CircuitBreaker, CircuitOpenError, ManualClock


def fail():
    raise RuntimeError("boom")


def test_opens_after_configured_failure_threshold():
    clock = ManualClock()
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout=10, clock=clock)

    with pytest.raises(RuntimeError):
        breaker.call(fail)
    assert breaker.failure_count == 1

    with pytest.raises(RuntimeError):
        breaker.call(fail)
    assert breaker.state.value == "open"

    with pytest.raises(CircuitOpenError):
        breaker.call(lambda: "blocked")


def test_success_while_closed_clears_accumulated_failures():
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout=10, clock=ManualClock())

    with pytest.raises(RuntimeError):
        breaker.call(fail)
    assert breaker.failure_count == 1

    assert breaker.call(lambda: "ok") == "ok"
    assert breaker.failure_count == 0
    assert breaker.state.value == "closed"


def test_constructor_rejects_invalid_threshold():
    with pytest.raises(ValueError):
        CircuitBreaker(failure_threshold=0)
