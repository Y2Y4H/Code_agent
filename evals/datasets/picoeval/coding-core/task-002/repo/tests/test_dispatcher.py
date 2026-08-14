from eventhub import Dispatcher, Registry, subscriptions_from_config


def test_configured_subscription_matches_canonical_publication():
    seen = []

    configured = subscriptions_from_config(
        {" Deploy.Finished ": "record"},
        {"record": seen.append},
    )
    dispatcher = Dispatcher(configured=configured)

    delivered = dispatcher.publish("deploy.finished", {"ok": True})
    assert delivered == 1
    assert seen == [{"ok": True}]


def test_registry_and_configured_handlers_can_both_receive_event():
    seen = []
    registry = Registry()
    registry.register("build.done", lambda payload: seen.append(("registry", payload)))

    configured = subscriptions_from_config(
        {"BUILD.DONE": "configured"},
        {"configured": lambda payload: seen.append(("config", payload))},
    )

    delivered = Dispatcher(registry, configured).publish(" build.done ", 42)
    assert delivered == 2
    assert seen == [("registry", 42), ("config", 42)]


def test_payload_string_is_not_normalized():
    seen = []
    registry = Registry()
    registry.register("notice.sent", seen.append)

    Dispatcher(registry).publish("NOTICE.SENT", " Keep THIS Case ")
    assert seen == [" Keep THIS Case "]
