import pytest
from retrykit import RetryPolicy

def test_policy_validation_accepts_defaults():
    RetryPolicy().validate()

def test_policy_validation_rejects_negative_attempts():
    with pytest.raises(ValueError):
        RetryPolicy(attempts=-1).validate()
