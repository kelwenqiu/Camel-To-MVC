"""Demo Orders API (intentionally vulnerable; do not deploy)."""

import sqlite3

import requests
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

from . import db
from .auth import get_current_user

app = FastAPI(title="Orders API")
CONN = sqlite3.connect(":memory:", check_same_thread=False)


def _seed() -> None:
    CONN.execute(
        "CREATE TABLE IF NOT EXISTS orders "
        "(id TEXT PRIMARY KEY, user_id TEXT, email TEXT, status TEXT, total INTEGER)"
    )
    CONN.executemany(
        "INSERT OR IGNORE INTO orders VALUES (?, ?, ?, ?, ?)",
        [(o["id"], o["user_id"], o["email"], o["status"], o["total"]) for o in db.ORDERS.values()],
    )


_seed()


class ReceiptRequest(BaseModel):
    callback_url: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/v1/orders/{order_id}")
def get_order(order_id: str, user: dict = Depends(get_current_user)):
    order = db.get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="order not found")
    return order


@app.get("/v1/orders/search")
def search_orders(q: str, user: dict = Depends(get_current_user)):
    cursor = CONN.cursor()
    query = f"SELECT id, status, total FROM orders WHERE user_id = '{user['id']}' AND email LIKE '%{q}%'"
    rows = cursor.execute(query).fetchall()
    return {"results": rows}


@app.post("/v1/orders/{order_id}/refund")
def refund_order(order_id: str, user: dict = Depends(get_current_user)):
    order = db.refund_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="order not found")
    return {"order_id": order_id, "status": order["status"]}


@app.post("/v1/orders/{order_id}/receipt")
def send_receipt(order_id: str, payload: ReceiptRequest, user: dict = Depends(get_current_user)):
    order = db.get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="order not found")
    response = requests.post(payload.callback_url, json=order, timeout=5)
    return {"delivered": response.status_code < 300}


@app.get("/v1/orders/export")
def export_orders(user: dict = Depends(get_current_user)):
    orders = db.list_orders()
    return {"count": len(orders), "orders": orders}
