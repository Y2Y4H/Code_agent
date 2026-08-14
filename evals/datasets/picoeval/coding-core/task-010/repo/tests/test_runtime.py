from pathlib import Path
import pytest
from runtimecfg import load_runtime

def runtime_file():
    return Path(__file__).parents[1] / "runtime.toml"

def test_file_values_survive_when_environment_is_empty():
    assert load_runtime(runtime_file(), {}) == {"debug": True, "timeout": 5}

def test_explicit_environment_overrides_file_values():
    assert load_runtime(
        runtime_file(),
        {"APP_DEBUG": "off", "APP_TIMEOUT": "12"},
    ) == {"debug": False, "timeout": 12}

def test_single_environment_override_does_not_reset_other_file_value():
    result = load_runtime(runtime_file(), {"APP_TIMEOUT": "9"})
    assert result == {"debug": True, "timeout": 9}

def test_invalid_explicit_boolean_is_rejected():
    with pytest.raises(ValueError):
        load_runtime(runtime_file(), {"APP_DEBUG": "sometimes"})
