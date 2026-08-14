from microapi import list_page
from microapi.cursors import decode_cursor
from microapi.sample_data import sample_items

def test_partial_page_has_no_next_cursor():
    result = list_page(sample_items(3), limit=5)
    assert len(result["items"]) == 3
    assert result["next_cursor"] is None

def test_exact_final_page_has_no_next_cursor():
    result = list_page(sample_items(4), limit=4)
    assert len(result["items"]) == 4
    assert result["next_cursor"] is None

def test_full_page_with_more_items_has_cursor():
    result = list_page(sample_items(5), limit=2)
    assert decode_cursor(result["next_cursor"]) == 2

def test_second_exact_page_finishes_without_cursor():
    first = list_page(sample_items(4), limit=2)
    second = list_page(sample_items(4), limit=2, cursor=first["next_cursor"])
    assert [x["id"] for x in second["items"]] == [2, 3]
    assert second["next_cursor"] is None
