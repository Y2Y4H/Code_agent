import pytest
from retrykit import retry_schedule

def test_schedule_starts_at_base_delay():
    assert retry_schedule(3, base_delay=0.25, multiplier=2, max_delay=5) == [0.25, 0.5, 1.0]

def test_schedule_respects_cap():
    assert retry_schedule(5, base_delay=1, multiplier=3, max_delay=5) == [1, 3, 5, 5, 5]

def test_zero_attempts_is_empty():
    assert retry_schedule(0) == []

def test_invalid_policy_is_rejected():
    with pytest.raises(ValueError):
        retry_schedule(2, base_delay=3, max_delay=2)
