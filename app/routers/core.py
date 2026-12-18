"""Spotify auth, live playback, listening history, background jobs."""

import asyncio
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.events import bus
from app.net import lan_urls, listen_host
from app.models import Play, SpotifyAuth
from app.security import require_api_key
from app.services.spotify import SpotifyError, get_spotify
from app.services.tracker import tracker

public = APIRouter(tags=["auth"])
router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])


@public.get("/health")
async def health() -> dict:
    return {"ok": True, "tracker_last_poll": tracker.last_poll_at, "tracker_error": tracker.last_error}


@public.get("/auth/spotify/login", dependencies=[Depends(require_api_key)])
async def spotify_login(db: AsyncSession = Depends(get_db)):
    """Open in a browser with ?api_key=... to connect your Spotify account."""
    if not get_settings().spotify_client_id:
        raise HTTPException(500, "SPOTIFY_CLIENT_ID is not configured")
    return RedirectResponse(await get_spotify().authorize_url(db))


@public.get("/auth/spotify/callback")
async def spotify_callback(code: str | None = None, state: str = "", error: str | None = None, db: AsyncSession = Depends(get_db)):
    if error or not code:
        raise HTTPException(400, f"Spotify authorization failed: {error}")
    try:
        auth = await get_spotify().exchange_code(db, code, state)
    except SpotifyError as e:
        raise HTTPException(400, str(e))
    return RedirectResponse(f"{get_settings().frontend_url}?spotify=connected&user={auth.display_name or auth.user_id}")


@router.post("/auth/spotify/authorize", tags=["auth"])
async def spotify_authorize(db: AsyncSession = Depends(get_db)) -> dict:
    """Let the dashboard start OAuth with its API key in a header."""
    settings = get_settings()
    if not settings.spotify_client_id or not settings.spotify_client_secret:
        raise HTTPException(503, "Configure SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET on the server first.")
    return {"url": await get_spotify().authorize_url(db)}


@router.get("/auth/status", tags=["auth"])
async def auth_status(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    auth = await db.get(SpotifyAuth, 1)
    s = get_settings()
    # The port we are actually serving on (e.g. `uvicorn --port 8021`), not just the configured one.
    port = (request.scope.get("server") or (None, None))[1] or s.port
    return {
        "spotify": {"connected": bool(auth), "user": auth.display_name if auth else None},
        "timezone": s.timezone,
        "telegram": bool(s.telegram_bot_token and s.telegram_chat_id),
        "lastfm": bool(s.lastfm_api_key),
        "listenbrainz": bool(s.listenbrainz_token and s.listenbrainz_username),
        "lan_urls": lan_urls(listen_host(), port),
        "spotify_login_origin": s.public_base_url.rstrip("/"),
        "prune": {"min_plays": s.prune_min_plays, "threshold": s.prune_threshold},
    }


@router.get("/now-playing", tags=["playback"])
async def now_playing() -> dict | None:
    return tracker.machine.now_playing()


@router.get("/stream", tags=["playback"])
async def stream(request: Request):
    """Server-Sent Events: `now_playing` (every poll) and `play_finished` (with skip/complete outcome).
    Browsers: new EventSource('/api/v1/stream?api_key=...')."""

    async def gen():
        q = bus.subscribe()
        try:
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15)
                    yield bus.format_sse(event)
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/playback/poll", tags=["playback"])
async def force_poll() -> dict:
    plays = await tracker.poll_once()
    return {"now_playing": tracker.machine.now_playing(), "finished": [p.outcome for p in plays]}


@router.get("/plays", tags=["playback"])
async def plays(
    limit: int = Query(50, le=500),
    before: datetime | None = None,
    outcome: str | None = None,
    track_id: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    q = select(Play).order_by(Play.started_at.desc()).limit(limit)
    if before:
        q = q.where(Play.started_at < before)
    if outcome:
        q = q.where(Play.outcome == outcome)
    if track_id:
        q = q.where(Play.track_id == track_id)
    return [
        {
            "id": p.id,
            "track_id": p.track_id,
            "name": p.track.name,
            "artists": p.track.artist_names,
            "album": p.track.album_name,
            "image_url": p.track.image_url,
            "started_at": p.started_at,
            "ended_at": p.ended_at,
            "played_ms": p.played_ms,
            "duration_ms": p.duration_ms,
            "outcome": p.outcome,
            "in_skip_storm": p.in_skip_storm,
            "context_uri": p.context_uri,
            "device": p.device_name,
            "source": p.source,
        }
        for p in (await db.execute(q)).scalars().all()
    ]


@router.post("/jobs/{name}/run", tags=["jobs"])
async def run_job(name: str) -> dict:
    """Run a background job now: backfill, feeds, recommendations, prune, weekly_report."""
    from app.jobs import JOBS

    if name not in JOBS:
        raise HTTPException(404, f"unknown job; choose from {sorted(JOBS)}")
    await JOBS[name]()
    return {"ran": name}
