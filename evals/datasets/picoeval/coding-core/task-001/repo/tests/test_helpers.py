from brieftext import clean_label, normalize_spaces


def test_normalize_spaces_collapses_mixed_whitespace():
    assert normalize_spaces("  a\tb\n c  ") == "a b c"


def test_clean_label_removes_only_trailing_colon():
    assert clean_label("  Build status:  ") == "Build status"
