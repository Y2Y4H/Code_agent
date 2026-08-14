from shipcalc import shipping_quote

def test_below_threshold_combines_base_and_remote_surcharge():
    assert shipping_quote(subtotal=50, weight_kg=2, zone="remote") == 15.0

def test_free_shipping_waives_base_but_keeps_remote_surcharge():
    assert shipping_quote(subtotal=75, weight_kg=2, zone="remote") == 7.0

def test_free_shipping_local_zone_is_zero():
    assert shipping_quote(subtotal=100, weight_kg=2, zone="local") == 0.0

def test_regional_surcharge_still_applies_above_threshold():
    assert shipping_quote(subtotal=120, weight_kg=0.5, zone="regional") == 2.5
