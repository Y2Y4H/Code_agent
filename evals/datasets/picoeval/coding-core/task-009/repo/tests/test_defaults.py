from minisvc.defaults import DEFAULT_HOST, DEFAULT_PORT

def test_defaults_are_stable():
    assert (DEFAULT_HOST, DEFAULT_PORT) == ("127.0.0.1", 8080)
