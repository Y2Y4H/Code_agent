import pytest

from eventhub import Registry


def test_registry_matches_case_and_surrounding_whitespace():
    seen = []
    registry = Registry()
    registry.register(" Build.Done ", seen.append)

    handlers = registry.handlers_for("build.done")
    assert len(handlers) == 1
    handlers[0]({"id": 7})
    assert seen == [{"id": 7}]


def test_registry_keeps_distinct_event_names_separate():
    registry = Registry()
    registry.register("build.started", lambda payload: None)
    assert registry.handlers_for("build.done") == ()


def test_invalid_event_name_is_rejected_on_lookup():
    registry = Registry()
    with pytest.raises(ValueError):
        registry.handlers_for("build..done")
