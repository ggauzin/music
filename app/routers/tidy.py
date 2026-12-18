"""Tidy up your music by hand: library browser, remove/keep, dislike now playing, player controls."""

from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Play, PlayOutcome, Removal
from app.security import require_api_key
from app.services import tidy
from app.services.spotify import SpotifyError, SpotifyNotConnected, get_spotify

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)], tags=["tidy"])


async def spotify_call(fn: Callable[[], Awaitable], player: bool = False):
    """Turn Spotify failures into messages the dashboard can show.

    player=True for playback control, where 404 means "no active device" and 403 means "needs Premium"."""
    try:
        return await fn()
    except SpotifyNotConnected:
        raise HTTPException(409, "Spotify is not connected yet.")
    except SpotifyError as e:
        if player and e.status == 404:
            raise HTTPException(409, "No active Spotify device. Start playing on any device first.")
        if player and e.status == 403:
            raise HTTPException(409, "Spotify refused that (Premium is needed to control playback).")
        if e.status == 403:
            raise HTTPException(409, "Spotify refused that. Try reconnecting Spotify.")
        raise HTTPException(502, str(e))


class TrackIds(BaseModel):
    track_ids: list[str] = Field(min_length=1, max_length=500)


class RemoveIn(TrackIds):
    include_playlists: bool = True


class RemovalIds(BaseModel):
    removal_ids: list[int] = Field(min_length=1, max_length=1000)


class DislikeIn(BaseModel):
    skip: bool = True
    include_playlists: bool = True
    track_id: str | None = None  # the track the dashboard shows; refused if Spotify has moved on


class PlayTrackIn(BaseModel):
    track_id: str


@router.get("/library/tracks")
async def library_tracks(
    sort: Literal["skip", "recent", "added", "stale"] = "skip",
    q: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    refresh: bool = False,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Your Liked Songs, with how you actually listen to each one."""
    return await spotify_call(lambda: tidy.library_view(db, get_spotify(), sort, q, offset, limit, refresh))


@router.post("/tracks/remove")
async def remove_tracks(body: RemoveIn, db: AsyncSession = Depends(get_db)) -> dict:
    """Remove tracks from Liked Songs (and your own playlists). Archived and undoable."""
    removed = await spotify_call(lambda: tidy.remove_tracks(db, get_spotify(), body.track_ids, body.include_playlists))
    return {"removed": removed}


@router.post("/tracks/keep")
async def keep_tracks(body: TrackIds, keep: bool = True, db: AsyncSession = Depends(get_db)) -> dict:
    """Mark tracks as keepers: they're never suggested for removal again. keep=false undoes it."""
    count = await spotify_call(lambda: tidy.keep_tracks(db, get_spotify(), body.track_ids, keep))
    return {"kept" if keep else "unkept": count}


@router.post("/removals/restore")
async def restore_removals(body: RemovalIds, db: AsyncSession = Depends(get_db)) -> dict:
    """Undo several removals at once. Restored tracks are protected."""
    return {"restored": await spotify_call(lambda: tidy.restore_many(db, get_spotify(), body.removal_ids))}


@router.post("/now-playing/dislike")
async def dislike_now_playing(body: DislikeIn | None = None, db: AsyncSession = Depends(get_db)) -> dict:
    """"Not for me": remove what's playing now and skip to the next track."""
    body = body or DislikeIn()
    # Ask Spotify, not the tracker's last poll: that can be a few seconds old.
    snapshot = await spotify_call(get_spotify().currently_playing)
    item = (snapshot or {}).get("item")
    if not item or item.get("type", "track") != "track":
        raise HTTPException(409, "Nothing is playing right now.")
    if not item.get("id") or item.get("is_local"):
        raise HTTPException(409, "Local files can't be removed from here.")
    if body.track_id and body.track_id != item["id"]:
        raise HTTPException(409, "The song changed before that reached Spotify, so nothing was removed. Try again.")
    track_id = item["id"]
    if body.skip:
        await spotify_call(get_spotify().skip_next, player=True)
    removed = await spotify_call(lambda: tidy.remove_tracks(db, get_spotify(), [track_id], body.include_playlists))
    return {"removed": removed[0] if removed else None, "skipped": body.skip}


@router.post("/player/play-track")
async def play_track(body: PlayTrackIn) -> dict:
    """Play one track on your active device, to judge it."""
    await spotify_call(lambda: get_spotify().play_uris([f"spotify:track:{body.track_id}"]), player=True)
    return {"ok": True}


@router.post("/player/{action}")
async def player(action: Literal["play", "pause", "next", "previous"]) -> dict:
    client = get_spotify()
    fn = {"play": client.resume, "pause": client.pause, "next": client.skip_next, "previous": client.skip_previous}
    await spotify_call(fn[action], player=True)
    return {"ok": True}


@router.get("/plays/recent-skips")
async def recent_skips(limit: int = Query(5, ge=1, le=50), db: AsyncSession = Depends(get_db)) -> list[dict]:
    """The latest tracks you skipped that are still in your music, newest first."""
    removed = set(
        (await db.execute(select(Removal.track_id).where(Removal.restored_at.is_(None)))).scalars().all()
    )
    q = (
        select(Play)
        .where(Play.outcome.in_([PlayOutcome.SKIPPED.value, PlayOutcome.EARLY_SKIP.value]))
        .order_by(Play.started_at.desc())
        .limit(200)
    )
    out, seen = [], set()
    for p in (await db.execute(q)).scalars().all():
        if p.track_id in seen or p.track_id in removed or p.track.protected:
            continue
        seen.add(p.track_id)
        out.append(
            {
                "track_id": p.track_id,
                "name": p.track.name,
                "artists": p.track.artist_names,
                "image_url": p.track.image_url,
                "outcome": p.outcome,
                "played_ms": p.played_ms,
                "duration_ms": p.duration_ms,
                "started_at": p.started_at,
            }
        )
        if len(out) >= limit:
            break
    return out
