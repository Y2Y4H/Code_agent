import pytest
from metricsfmt import human_bytes

def test_bytes_below_first_boundary():
    assert human_bytes(1023) == "1023 B"

def test_exact_kib_boundary_rolls_unit():
    assert human_bytes(1024) == "1.0 KiB"

def test_exact_mib_boundary_rolls_unit():
    assert human_bytes(1024 * 1024) == "1.0 MiB"

def test_negative_size_rejected():
    with pytest.raises(ValueError):
        human_bytes(-1)
