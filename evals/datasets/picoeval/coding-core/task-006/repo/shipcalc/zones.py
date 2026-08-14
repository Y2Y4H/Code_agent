SURCHARGES = {"local": 0.0, "regional": 2.5, "remote": 7.0}

def zone_surcharge(zone: str) -> float:
    try:
        return SURCHARGES[zone]
    except KeyError as exc:
        raise ValueError(f"unknown zone: {zone}") from exc
