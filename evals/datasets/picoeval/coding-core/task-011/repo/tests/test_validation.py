import pytest
from microapi import list_page

def test_non_positive_limit_rejected():
    with pytest.raises(ValueError):
        list_page([], limit=0)
