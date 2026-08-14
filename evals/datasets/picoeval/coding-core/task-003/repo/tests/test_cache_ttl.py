import pytest
from expiring_cache import TTLCache

def test_entry_expires_at_boundary():
    cache = TTLCache(maxsize=2)
    cache.set("a", "value", ttl=5, now=10)
    assert cache.get("a", now=14.999) == "value"
    assert cache.get("a", now=15) is None

def test_invalid_ttl_rejected():
    cache = TTLCache()
    with pytest.raises(ValueError):
        cache.set("a", 1, ttl=0, now=0)
