import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app.config import get_settings
from app.security import require_api_key
from app.services.telegram import bot

public = APIRouter(tags=["telegram"])
router = APIRouter(prefix="/api/v1/telegram", dependencies=[Depends(require_api_key)], tags=["telegram"])


@public.post("/telegram/webhook")
async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)) -> dict:
    expected = get_settings().telegram_webhook_secret
    if not expected or not secrets.compare_digest(x_telegram_bot_api_secret_token or "", expected):
        raise HTTPException(401)
    await bot.handle_update(await request.json())
    return {"ok": True}


@router.post("/set-webhook")
async def set_webhook() -> dict:
    """Switch Telegram to webhook mode (requires PUBLIC_BASE_URL to be HTTPS and reachable,
    TELEGRAM_WEBHOOK_SECRET set, and TELEGRAM_USE_POLLING=false)."""
    s = get_settings()
    if not s.telegram_webhook_secret:
        raise HTTPException(400, "set TELEGRAM_WEBHOOK_SECRET first")
    result = await bot.api(
        "setWebhook",
        url=f"{s.public_base_url.rstrip('/')}/telegram/webhook",
        secret_token=s.telegram_webhook_secret,
        allowed_updates=["message", "callback_query"],
    )
    return {"ok": result}


@router.post("/test")
async def test() -> dict:
    if not bot.enabled:
        raise HTTPException(400, "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required")
    await bot.send("👋 music-habits is connected.")
    return {"sent": True}
