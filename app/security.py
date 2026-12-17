import secrets

from fastapi import Header, HTTPException, Query

from app.config import get_settings


async def require_api_key(
    x_api_key: str | None = Header(default=None),
    api_key: str | None = Query(default=None, description="Alternative to the header, for EventSource"),
) -> None:
    supplied = x_api_key or api_key or ""
    if not secrets.compare_digest(supplied, get_settings().api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
