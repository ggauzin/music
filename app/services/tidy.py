"""Hands-on tidying: browse Liked Songs with your own stats, remove or keep tracks, dislike what's playing."""

import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models import Removal, Track
from app.services import skips
from app.services.spotify import SpotifyClient, upsert_track

LIBRARY_TTL_S = 300

_library: dict = {"at": 0.0, "rows": None}


def invalidate_library(removed_ids: set[str] | None = None) -> None:
    """Forget the cached Liked Songs (or just drop some ids from it)."""
    if removed_ids is None or _library["rows"] is None:
        _library.update(at=0.0, rows=None)
    else:
        _library["rows"] = [r for r in _library["rows"] if r["track"]["id"] not in removed_ids]


async def liked_songs(client: SpotifyClient, refresh: bool = False) -> list[dict]:
    if refresh or _library["rows"] is None or time.monotonic() - _library["at"] > LIBRARY_TTL_S:
        _library.update(rows=await client.saved_tracks(), at=time.monotonic())
    return _library["rows"]


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


async def library_view(
    db: AsyncSession,
    client: SpotifyClient,
    sort: str = "skip",
    q: str = "",
    offset: int = 0,
    limit: int = 50,
    refresh: bool = False,
    settings: Settings | None = None,
) -> dict:
    settings = settings or get_settings()
    rows = await liked_songs(client, refresh)
    scores = {s.track.id: s for s in await skips.compute_skip_scores(db, settings)}
    protected = set((await db.execute(select(Track.id).where(Track.protected.is_(True)))).scalars().all())
    needle = q.strip().lower()

    items = []
    for row in rows:
        t = row["track"]
        artists = [a["name"] for a in t.get("artists", [])]
        album = t.get("album") or {}
        if needle and needle not in (t["name"] + " " + " ".join(artists) + " " + (album.get("name") or "")).lower():
            continue
        s = scores.get(t["id"])
        images = album.get("images") or []
        is_protected = t["id"] in protected
        items.append(
            {
                "track_id": t["id"],
                "name": t["name"],
                "artists": ", ".join(artists),
                "album": album.get("name"),
                "image_url": images[-2 if len(images) > 1 else 0]["url"] if images else None,
                "duration_ms": t.get("duration_ms") or 0,
                "added_at": row.get("added_at"),
                "plays": s.plays if s else 0,
                "skips": s.skips if s else 0,
                "early_skips": s.early_skips if s else 0,
                "completions": s.completions if s else 0,
                "score": round(s.score, 3) if s else None,
                "recent_skip_streak": s.recent_streak if s else 0,
                "last_played_at": _iso(s.last_played_at) if s else None,
                "protected": is_protected,
                "candidate": bool(
                    s and s.plays >= settings.prune_min_plays and s.score >= settings.prune_threshold and not is_protected
                ),
            }
        )

    if sort == "skip":
        items.sort(key=lambda i: (i["score"] is None, -(i["score"] or 0), -i["plays"]))
    elif sort == "recent":
        items.sort(key=lambda i: i["last_played_at"] or "", reverse=True)
    elif sort == "stale":
        # Liked long ago and not played lately (or never) first.
        items.sort(key=lambda i: (i["last_played_at"] or "", i["added_at"] or ""))
    # "added" keeps Spotify's order: newest first.
    return {"total": len(items), "offset": offset, "items": items[offset : offset + limit]}


async def _ensure_tracks(db: AsyncSession, client: SpotifyClient, track_ids: list[str]) -> None:
    """Removals reference local tracks, so store any we haven't heard yet."""
    cached = {r["track"]["id"]: r["track"] for r in (_library["rows"] or [])}
    for tid in track_ids:
        if await db.get(Track, tid):
            continue
        item = cached.get(tid) or await client.track(tid)
        await upsert_track(db, item)
    await db.commit()


async def remove_tracks(
    db: AsyncSession, client: SpotifyClient, track_ids: list[str], include_playlists: bool = True
) -> list[dict]:
    track_ids = list(dict.fromkeys(track_ids))
    await _ensure_tracks(db, client, track_ids)
    scores = {s.track.id: s for s in await skips.compute_skip_scores(db)}
    entries = []
    for tid in track_ids:
        track = await db.get(Track, tid)
        track.protected = False  # an explicit removal overrides an earlier Keep
        s = scores.get(tid)
        entries.append(
            {"track_id": tid, "name": track.name, "artists": track.artist_names, "score": round(s.score, 3) if s else 0.0}
        )
    result = await skips.remove_entries(db, client, entries, dry_run=False, include_playlists=include_playlists)
    invalidate_library({a["track_id"] for a in result["actions"] if "library" in a["remove_from"]})
    return [
        {
            "track_id": a["track_id"],
            "name": a["name"],
            "artists": a["artists"],
            "removed_from": a["remove_from"],
            "playlists": [p["name"] for p in a["playlists"]],
            "removal_ids": a["removal_ids"],
        }
        for a in result["actions"]
    ]


async def keep_tracks(db: AsyncSession, client: SpotifyClient, track_ids: list[str], keep: bool = True) -> int:
    await _ensure_tracks(db, client, track_ids)
    for tid in track_ids:
        (await db.get(Track, tid)).protected = keep
    await db.commit()
    return len(track_ids)


async def restore_many(db: AsyncSession, client: SpotifyClient, removal_ids: list[int]) -> list[int]:
    restored = []
    for rid in removal_ids:
        removal = await db.get(Removal, rid)
        if removal and not removal.restored_at:
            await skips.restore(db, client, rid)
            restored.append(rid)
    invalidate_library()
    return restored
