def sample_items(count: int) -> list[dict]:
    return [{"id": i, "name": f"item-{i}"} for i in range(count)]
