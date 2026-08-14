from orderapi import OrderStore, patch_order
from orderapi.models import Order

def make_store():
    store = OrderStore()
    store.add(Order("o-1", "pending", version=1))
    return store

def test_quoted_if_match_is_accepted_and_response_etag_is_quoted():
    response = patch_order(make_store(), "o-1", {"status": "paid"}, {"If-Match": '"1"'})
    assert response["status"] == 200
    assert response["body"]["version"] == 2
    assert response["headers"]["ETag"] == '"2"'

def test_weak_if_match_is_accepted():
    response = patch_order(make_store(), "o-1", {"status": "paid"}, {"If-Match": 'W/"1"'})
    assert response["status"] == 200
    assert response["headers"]["ETag"] == '"2"'

def test_version_conflict_returns_precondition_failed():
    response = patch_order(make_store(), "o-1", {"status": "paid"}, {"If-Match": '"2"'})
    assert response["status"] == 412

def test_missing_if_match_returns_428():
    response = patch_order(make_store(), "o-1", {"status": "paid"}, {})
    assert response["status"] == 428
