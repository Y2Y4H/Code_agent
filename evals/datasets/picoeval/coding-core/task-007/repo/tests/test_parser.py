from logparse import parse_line

def test_parses_simple_fields():
    assert parse_line("level=info code=200") == {"level": "info", "code": "200"}

def test_quoted_value_can_contain_spaces():
    assert parse_line('level=error msg="disk almost full" code=507') == {
        "level": "error",
        "msg": "disk almost full",
        "code": "507",
    }

def test_non_field_tokens_are_ignored():
    assert parse_line("noise user=alice trailing") == {"user": "alice"}

def test_blank_line_is_empty():
    assert parse_line("   ") == {}
