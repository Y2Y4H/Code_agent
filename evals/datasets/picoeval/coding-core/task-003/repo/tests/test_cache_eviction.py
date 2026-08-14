from expiring_cache import TTLCache

def test_refreshing_existing_key_makes_it_recent():
    cache = TTLCache(maxsize=2)
    cache.set("a", 1, ttl=100, now=0)
    cache.set("b", 2, ttl=100, now=0)
    cache.set("a", 10, ttl=100, now=1)
    cache.set("c", 3, ttl=100, now=2)

    assert cache.get("a", now=3) == 10
    assert cache.get("b", now=3) is None
    assert cache.get("c", now=3) == 3

def test_get_updates_recency():
    cache = TTLCache(maxsize=2)
    cache.set("a", 1, ttl=100, now=0)
    cache.set("b", 2, ttl=100, now=0)
    assert cache.get("a", now=1) == 1
    cache.set("c", 3, ttl=100, now=2)
    assert cache.get("b", now=3) is None
