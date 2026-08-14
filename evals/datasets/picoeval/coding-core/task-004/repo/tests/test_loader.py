from appcfg import load_settings

def test_nested_override_preserves_sibling_defaults():
    result = load_settings({"http": {"port": 9000}})
    assert result["http"] == {
        "host": "127.0.0.1",
        "port": 9000,
        "timeouts": {"connect": 2, "read": 10},
    }

def test_deep_override_preserves_other_timeout():
    result = load_settings({"http": {"timeouts": {"read": 30}}})
    assert result["http"]["timeouts"] == {"connect": 2, "read": 30}

def test_top_level_override_still_works():
    result = load_settings({"logging": {"level": "DEBUG"}})
    assert result["logging"]["level"] == "DEBUG"
    assert result["logging"]["json"] is False

def test_input_mapping_is_not_mutated():
    overrides = {"http": {"port": 9001}}
    load_settings(overrides)
    assert overrides == {"http": {"port": 9001}}
