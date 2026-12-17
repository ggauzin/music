"""Recommendations, skip analysis/pruning, RSS feeds."""

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Feed, FeedItem, Recommendation, Removal, Track
from app.security import require_api_key
from app.services import discovery, feeds, skips
from app.services.http import get_http
from app.services.spotify import get_spotify

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])


def rec_out(r: Recommendation) -> dict:
    return {
        "id": r.id,
        "artist": r.artist_name,
        "track": r.track_name,
        "spotify_track_id": r.spotify_track_id,
        "spotify_url": f"https://open.spotify.com/track/{r.spotify_track_id}" if r.spotify_track_id else None,
        "image_url": r.image_url,
        "sources": r.sources,
        "reason": r.reason,
        "score": r.score,
        "status": r.status,
        "created_at": r.created_at,
        "decided_at": r.decided_at,
    }


# ---------- recommendations ----------
@router.get("/recommendations", tags=["recommendations"])
async def list_recs(status: str = "pending", limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)) -> list[dict]:
    q = select(Recommendation).order_by(Recommendation.score.desc(), Recommendation.created_at.desc()).limit(limit)
    if status != "all":
        q = q.where(Recommendation.status == status)
    return [rec_out(r) for r in (await db.execute(q)).scalars().all()]


@router.post("/recommendations/generate", tags=["recommendations"])
async def generate(db: AsyncSession = Depends(get_db)) -> list[dict]:
    """Ask Last.fm / Deezer / ListenBrainz for tracks like your current favourites."""
    return [rec_out(r) for r in await discovery.generate(db, get_spotify(), get_http())]


class Ids(BaseModel):
    ids: list[int]


@router.post("/recommendations/accept", tags=["recommendations"])
async def accept(body: Ids, db: AsyncSession = Depends(get_db)) -> list[dict]:
    """Add to the Discovery Inbox playlist. Finish a track twice and it's saved to your library;
    skip it twice and it's removed."""
    return [rec_out(r) for r in await discovery.accept(db, get_spotify(), body.ids)]


@router.post("/recommendations/reject", tags=["recommendations"])
async def reject(body: Ids, db: AsyncSession = Depends(get_db)) -> dict:
    return {"rejected": await discovery.reject(db, body.ids)}


# ---------- skips ----------
@router.get("/skips/scores", tags=["skips"])
async def skip_scores(limit: int = Query(100, le=1000), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return [s.as_dict() for s in (await skips.compute_skip_scores(db))[:limit]]


@router.get("/skips/candidates", tags=["skips"])
async def skip_candidates(db: AsyncSession = Depends(get_db)) -> list[dict]:
    """Tracks you skip so consistently they should leave your rotation."""
    return [s.as_dict() for s in await skips.prune_candidates(db)]


@router.get("/skips/insights", tags=["skips"])
async def skip_insights(days: int = Query(30, ge=1, le=365), db: AsyncSession = Depends(get_db)) -> dict:
    return await skips.skip_insights(db, days)


class PruneIn(BaseModel):
    dry_run: bool = True
    track_ids: list[str] | None = None
    include_playlists: bool = True


@router.post("/skips/prune", tags=["skips"])
async def prune(body: PruneIn, db: AsyncSession = Depends(get_db)) -> dict:
    """Remove candidates from your library and your own playlists. dry_run=true (default) only shows the plan."""
    return await skips.prune(db, get_spotify(), body.track_ids, body.dry_run, body.include_playlists)


@router.get("/skips/removals", tags=["skips"])
async def removals(db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(Removal).order_by(Removal.removed_at.desc()).limit(500))).scalars().all()
    return [
        {
            "id": r.id,
            "track_id": r.track_id,
            "name": r.track.name,
            "artists": r.track.artist_names,
            "image_url": r.track.image_url,
            "removed_from": r.removed_from,
            "score": r.score,
            "removed_at": r.removed_at,
            "restored_at": r.restored_at,
        }
        for r in rows
    ]


@router.post("/skips/removals/{removal_id}/restore", tags=["skips"])
async def restore(removal_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    try:
        r = await skips.restore(db, get_spotify(), removal_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return {"restored": r.id, "track_id": r.track_id, "protected": True}


@router.put("/tracks/{track_id}/protected", tags=["skips"])
async def set_protected(track_id: str, protected: bool = True, db: AsyncSession = Depends(get_db)) -> dict:
    """Protected tracks are never pruned, however often you skip them."""
    track = await db.get(Track, track_id)
    if not track:
        raise HTTPException(404)
    track.protected = protected
    await db.commit()
    return {"track_id": track_id, "protected": protected}


# ---------- feeds ----------
class FeedIn(BaseModel):
    url: str
    name: str = ""


class FeedPatch(BaseModel):
    name: str | None = None
    enabled: bool | None = None


def feed_out(f: Feed) -> dict:
    return {"id": f.id, "url": f.url, "name": f.name, "enabled": f.enabled, "last_fetched_at": f.last_fetched_at, "last_error": f.last_error}


@router.get("/feeds", tags=["feeds"])
async def list_feeds(db: AsyncSession = Depends(get_db)) -> list[dict]:
    await feeds.seed_feeds(db)
    return [feed_out(f) for f in (await db.execute(select(Feed))).scalars().all()]


@router.post("/feeds", status_code=201, tags=["feeds"])
async def add_feed(body: FeedIn, db: AsyncSession = Depends(get_db)) -> dict:
    if not body.url.startswith(("http://", "https://")):
        raise HTTPException(422, "url must be http(s)")
    feed = Feed(url=body.url, name=body.name)
    db.add(feed)
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "feed already exists")
    return feed_out(feed)


@router.patch("/feeds/{feed_id}", tags=["feeds"])
async def patch_feed(feed_id: int, body: FeedPatch, db: AsyncSession = Depends(get_db)) -> dict:
    feed = await db.get(Feed, feed_id)
    if not feed:
        raise HTTPException(404)
    if body.name is not None:
        feed.name = body.name
    if body.enabled is not None:
        feed.enabled = body.enabled
    await db.commit()
    return feed_out(feed)


@router.delete("/feeds/{feed_id}", status_code=204, tags=["feeds"])
async def delete_feed(feed_id: int, db: AsyncSession = Depends(get_db)) -> None:
    feed = await db.get(Feed, feed_id)
    if not feed:
        raise HTTPException(404)
    feed.enabled = False  # keep items for history
    await db.commit()


@router.get("/feeds/items", tags=["feeds"])
async def feed_items(
    min_relevance: float = 0.0, limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)
) -> list[dict]:
    q = (
        select(FeedItem)
        .where(FeedItem.relevance >= min_relevance)
        .order_by(FeedItem.published_at.desc().nullslast())
        .limit(limit)
    )
    return [
        {
            "id": i.id,
            "feed": i.feed.name,
            "title": i.title,
            "link": i.link,
            "published_at": i.published_at,
            "artist": i.artist_guess,
            "album": i.album_guess,
            "relevance": i.relevance,
            "relevance_reason": i.relevance_reason,
            "spotify_album_url": f"https://open.spotify.com/album/{i.spotify_album_id}" if i.spotify_album_id else None,
        }
        for i in (await db.execute(q)).scalars().all()
    ]


@router.post("/feeds/refresh", tags=["feeds"])
async def refresh_feeds() -> dict:
    from app.jobs import feeds_job

    await feeds_job()
    return {"ok": True}
