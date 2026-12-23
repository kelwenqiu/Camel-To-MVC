"""In-memory data used by the demo Orders API."""

ORDERS = {
    "ord-1001": {
        "id": "ord-1001",
        "user_id": "user-alice",
        "email": "alice@example.test",
        "status": "paid",
        "total": 4200,
        "card_last4": "4242",
    },
    "ord-1002": {
        "id": "ord-1002",
        "user_id": "user-bob",
        "email": "bob@example.test",
        "status": "paid",
        "total": 9900,
        "card_last4": "1881",
    },
}


def get_order(order_id: str):
    return ORDERS.get(order_id)


def list_orders():
    return list(ORDERS.values())


def refund_order(order_id: str):
    order = ORDERS.get(order_id)
    if not order:
        return None
    order["status"] = "refunded"
    return order
