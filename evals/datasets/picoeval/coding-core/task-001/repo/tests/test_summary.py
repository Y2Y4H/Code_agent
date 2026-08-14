import pytest

from brieftext import compact_summary


def test_short_text_is_normalized_but_not_truncated():
    assert compact_summary("  status\n is   green ", 30) == "status is green"


def test_summary_respects_limit_when_suffix_is_added():
    result = compact_summary("alpha beta gamma delta", 13)
    assert result == "alpha beta..."
    assert len(result) <= 13


def test_custom_suffix_counts_toward_limit():
    result = compact_summary("deploy completed with warnings", 18, suffix=" [more]")
    assert result == "deploy [more]"
    assert len(result) <= 18


def test_tiny_limit_clips_suffix():
    assert compact_summary("abcdef", 2, suffix="...") == ".."


def test_zero_limit_returns_empty_string():
    assert compact_summary("abcdef", 0) == ""


def test_negative_limit_is_rejected():
    with pytest.raises(ValueError):
        compact_summary("abcdef", -1)
