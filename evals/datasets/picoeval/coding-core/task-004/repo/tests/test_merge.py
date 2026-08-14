from appcfg.merge import deep_merge

def test_deep_merge_does_not_mutate_base():
    base = {"a": {"b": 1, "c": 2}}
    result = deep_merge(base, {"a": {"b": 9}})
    assert result == {"a": {"b": 9, "c": 2}}
    assert base == {"a": {"b": 1, "c": 2}}
