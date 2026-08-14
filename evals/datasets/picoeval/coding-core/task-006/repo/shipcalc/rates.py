def base_rate(weight_kg: float) -> float:
    if weight_kg <= 0:
        raise ValueError("weight_kg must be positive")
    if weight_kg <= 1:
        return 5.0
    if weight_kg <= 5:
        return 8.0
    return 12.0
