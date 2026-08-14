from eventlog import Event, coalesce_events

def e(entity, kind, value):
    return Event(entity, kind, {"value": value})

def test_adjacent_same_key_keeps_latest():
    assert coalesce_events([e("a", "update", 1), e("a", "update", 2)]) == [
        e("a", "update", 2)
    ]

def test_non_adjacent_repeat_is_preserved():
    assert coalesce_events([
        e("a", "update", 1),
        e("b", "update", 9),
        e("a", "update", 2),
    ]) == [
        e("a", "update", 1),
        e("b", "update", 9),
        e("a", "update", 2),
    ]

def test_different_kind_breaks_coalescing_group():
    assert coalesce_events([
        e("a", "update", 1),
        e("a", "delete", 2),
        e("a", "update", 3),
    ]) == [
        e("a", "update", 1),
        e("a", "delete", 2),
        e("a", "update", 3),
    ]

def test_empty_input():
    assert coalesce_events([]) == []
