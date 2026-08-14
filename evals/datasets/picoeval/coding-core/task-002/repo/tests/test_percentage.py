import pytest
from metricsfmt import percentage

def test_percentage_formats_one_decimal():
    assert percentage(1, 4) == "25.0%"

def test_percentage_rejects_zero_whole():
    with pytest.raises(ValueError):
        percentage(1, 0)
