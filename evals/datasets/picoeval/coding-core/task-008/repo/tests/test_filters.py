from eventlog import Event
from eventlog.filters import by_kind

def test_filter_by_kind_preserves_order():
    events = [
        Event("a", "update", {}),
        Event("b", "delete", {}),
        Event("c", "update", {}),
    ]
    assert [e.entity_id for e in by_kind(events, "update")] == ["a", "c"]
