import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KV


async def kv_get(db: AsyncSession, key: str, default: Any = None) -> Any:
    row = await db.get(KV, key)
    return json.loads(row.value) if row else default


async def kv_set(db: AsyncSession, key: str, value: Any) -> None:
    row = await db.get(KV, key)
    if row:
        row.value = json.dumps(value)
    else:
        db.add(KV(key=key, value=json.dumps(value)))
    await db.commit()
