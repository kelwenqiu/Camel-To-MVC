"""Demo authentication dependency (intentionally vulnerable)."""

import jwt
from fastapi import Header, HTTPException


def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.split(" ", 1)[1]
    try:
        payload = jwt.decode(token, options={"verify_signature": False})
    except Exception as exc:
        raise HTTPException(status_code=401, detail="invalid token") from exc
    return {"id": payload.get("sub"), "role": payload.get("role", "customer")}
