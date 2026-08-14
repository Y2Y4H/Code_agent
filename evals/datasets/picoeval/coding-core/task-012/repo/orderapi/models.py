from dataclasses import dataclass

@dataclass
class Order:
    order_id: str
    status: str
    version: int = 1

    def to_dict(self) -> dict:
        return {"order_id": self.order_id, "status": self.status, "version": self.version}
