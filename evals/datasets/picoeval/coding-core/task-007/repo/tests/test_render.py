from logparse.render import render_fields

def test_render_fields_is_deterministic():
    assert render_fields({"b": "2", "a": "1"}) == "a=1 b=2"
