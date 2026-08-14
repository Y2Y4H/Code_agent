from runtimecfg.schema import unknown_keys

def test_unknown_keys_reports_only_extras():
    assert unknown_keys({"debug": True, "other": 1}) == {"other"}
