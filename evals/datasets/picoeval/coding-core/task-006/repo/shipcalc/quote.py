from __future__ import annotations

from .rates import base_rate
from .zones import zone_surcharge

FREE_SHIPPING_MIN = 75.0

def shipping_quote(*, subtotal: float, weight_kg: float, zone: str) -> float:
    if subtotal < 0:
        raise ValueError("subtotal must be non-negative")
    if subtotal >= FREE_SHIPPING_MIN:
        return 0.0

    cost = base_rate(weight_kg) + zone_surcharge(zone)
    return round(cost, 2)
