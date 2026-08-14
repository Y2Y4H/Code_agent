from orderapi import OrderStore, patch_order
from orderapi.models import Order

def make_store():
    store = OrderStore()
    store.add(Order("o-1", "pending", version=1))
    return store

def test_invalid_status_returns_400_before_update():
    response = patch_order(make_store(), "o-1", {"status": "mystery"}, {"If-Match": '"1"'})
    assert response["status"] == 400

def test_unknown_order_returns_404_with_valid_etag():
    response = patch_order(make_store(), "missing", {"status": "paid"}, {"If-Match": '"1"'})
    assert response["status"] == 404
