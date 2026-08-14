from .errors import VersionConflict
from .models import Order

class OrderStore:
    def __init__(self):
        self._orders: dict[str, Order] = {}

    def add(self, order: Order) -> None:
        self._orders[order.order_id] = order

    def update(self, order_id: str, changes: dict, *, expected_version: int) -> Order:
        order = self._orders[order_id]
        if order.version != expected_version:
            raise VersionConflict()
        if "status" in changes:
            order.status = changes["status"]
        order.version += 1
        return order
