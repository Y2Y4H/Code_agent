import pytest
from shipcalc import shipping_quote
from shipcalc.rates import base_rate

def test_negative_subtotal_rejected():
    with pytest.raises(ValueError):
        shipping_quote(subtotal=-1, weight_kg=1, zone="local")

def test_non_positive_weight_rejected_when_base_shipping_is_needed():
    with pytest.raises(ValueError):
        base_rate(0)
