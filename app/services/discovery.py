"""Discovery loop: gather recommendations from external APIs, push them to a Discovery Inbox
playlist, then let your listening decide — tracks you finish get saved to your library,
tracks you skip get dropped again."""

import asyncio
import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models import Artist, Play, PlayOutcome, Recommendation, RecStatus, Removal, Track
from app.services.sources import Candidate, Deezer, LastFM, ListenBrainz
from app.services.spotify import SpotifyClient, _norm

log = logging.getLogger(__name__)

SOURCE_WEIGHT = {"listenbrainz": 1.0, "lastfm": 1.0, "deezer": 0.7, "rss": 0.9}


async def pick_seeds(db: AsyncSession, days: int = 21, n_tracks: int = 5, n_artists: int = 5) -> dict:
    """Your current favourites: tracks you finish most often lately, and their artists."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (
        await db.execute(
            select(Play.track_id, func.count())
            .where(Play.started_at >= since, Play.outcome.in_([PlayOutcome.COMPLETED.value, PlayOutcome.UNKNOWN.value]))
            .group_by(Play.track_id)
            .order_by(func.count().desc())
            .limit(50)
        )
    ).all()
    tracks: list[Track] = [t for tid, _ in rows if (t := await db.get(Track, tid))]
    artist_counts: Counter = Counter()
    for (tid, count), t in zip(rows, tracks):
        for a in t.artists:
            artist_counts[a.name] += count
    return {
        "tracks": [(t.artists[0].name, t.name) for t in tracks[:n_tracks] if t.artists],
        "artists": [name for name, _ in artist_counts.most_common(n_artists)],
    }


async def _known_keys(db: AsyncSession) -> set[tuple[str, str]]:
    keys = set()
    for t in (await db.execute(select(Track))).scalars().all():
        for a in t.artists:
            keys.add((_norm(a.name), _norm(t.name)))
    for r in (await db.execute(select(Recommendation.artist_name, Recommendation.track_name))).all():
        keys.add((_norm(r[0]), _norm(r[1])))
    return keys


async def disliked_artists(db: AsyncSession, min_plays: int = 5, max_skip_rate: float = 0.6) -> set[str]:
    """Artists you mostly skip, or whose recommendations you keep rejecting."""
    since = datetime.now(timezone.utc) - timedelta(days=90)
    plays = (
        (await db.execute(select(Play).where(Play.started_at >= since, Play.outcome != PlayOutcome.UNKNOWN.value)))
        .scalars()
        .all()
    )
    stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for p in plays:
        for a in p.track.artists:
            stats[_norm(a.name)][0] += 1
            stats[_norm(a.name)][1] += int(p.is_skip)
    out = {a for a, (n, s) in stats.items() if n >= min_plays and s / n >= max_skip_rate}
    rejected = (
        await db.execute(
            select(Recommendation.artist_name, func.count())
            .where(Recommendation.status.in_([RecStatus.REJECTED.value, RecStatus.DROPPED.value]))
            .group_by(Recommendation.artist_name)
        )
    ).all()
    out |= {_norm(name) for name, n in rejected if n >= 3}
    return out


def merge_candidates(candidates: list[Candidate], known_artists: set[str]) -> list[dict]:
    """Combine results from all sources. Tracks suggested by several sources rank higher,
    and artists you have never heard get a small novelty boost."""
    merged: dict[tuple[str, str], dict] = {}
    for c in candidates:
        key = (_norm(c.artist), _norm(c.track))
        if not key[0] or not key[1]:
            continue
        m = merged.setdefault(
            key, {"artist": c.artist, "track": c.track, "score": 0.0, "sources": set(), "seeds": set()}
        )
        m["score"] += c.score * SOURCE_WEIGHT.get(c.source.split(":")[0], 0.5)
        m["sources"].add(c.source)
        if c.seed:
            m["seeds"].add(c.seed)
    for key, m in merged.items():
        m["score"] *= 1 + 0.5 * (len(m["sources"]) - 1)
        if key[0] not in known_artists:
            m["score"] *= 1.15
            m["new_artist"] = True
    return sorted(merged.values(), key=lambda m: m["score"], reverse=True)


async def generate(
    db: AsyncSession, client: SpotifyClient, http: httpx.AsyncClient, settings: Settings | None = None
) -> list[Recommendation]:
    settings = settings or get_settings()
    seeds = await pick_seeds(db)
    if not seeds["tracks"] and not seeds["artists"]:
        # brand-new install: fall back to Spotify's own top lists
        top_tracks = await client.top("tracks", limit=10)
        seeds["tracks"] = [(t["artists"][0]["name"], t["name"]) for t in top_tracks[:5] if t.get("artists")]
        seeds["artists"] = [a["name"] for a in (await client.top("artists", limit=5))]

    lastfm, deezer, lb = LastFM(http, settings), Deezer(http), ListenBrainz(http, settings)
    jobs = []
    if lastfm.enabled:
        jobs += [lastfm.similar_tracks(a, t) for a, t in seeds["tracks"]]
    jobs += [deezer.related_tracks(a) for a in seeds["artists"]]
    if lb.enabled:
        jobs.append(lb.recommendations())
    candidates: list[Candidate] = []
    for result in await asyncio.gather(*jobs, return_exceptions=True):
        if isinstance(result, Exception):
            log.warning("recommendation source failed: %s", result)
        else:
            candidates.extend(result)

    known = await _known_keys(db)
    known_artists = {_norm(a) for a in (await db.execute(select(Artist.name))).scalars().all()}
    disliked = await disliked_artists(db)
    removed = set((await db.execute(select(Removal.track_id))).scalars().all())
    merged = [
        m
        for m in merge_candidates(candidates, known_artists)
        if (_norm(m["artist"]), _norm(m["track"])) not in known and _norm(m["artist"]) not in disliked
    ]

    created: list[Recommendation] = []
    per_artist: Counter = Counter()
    for m in merged:
        if len(created) >= settings.recs_per_run:
            break
        if per_artist[_norm(m["artist"])] >= 2:  # keep it varied
            continue
        try:
            hit = await client.search_track(m["artist"], m["track"])
        except Exception as e:
            log.warning("spotify search failed for %s – %s: %s", m["artist"], m["track"], e)
            continue
        if not hit or hit["id"] in removed:
            continue
        exists = (
            await db.execute(select(Recommendation.id).where(Recommendation.spotify_track_id == hit["id"]))
        ).first()
        if exists or await db.get(Track, hit["id"]):
            continue
        per_artist[_norm(m["artist"])] += 1
        images = (hit.get("album") or {}).get("images") or []
        seeds_txt = ", ".join(sorted(m["seeds"])[:2])
        rec = Recommendation(
            artist_name=m["artist"],
            track_name=m["track"],
            spotify_track_id=hit["id"],
            image_url=images[0]["url"] if images else None,
            sources=sorted(m["sources"]),
            reason=(f"Similar to {seeds_txt}" if seeds_txt else "Picked for you by " + ", ".join(sorted(m["sources"])))
            + (" · new artist for you" if m.get("new_artist") else ""),
            score=round(m["score"], 4),
        )
        db.add(rec)
        created.append(rec)
    await db.commit()
    return created


async def add_recommendation(
    db: AsyncSession,
    artist: str,
    track: str,
    spotify_track_id: str,
    source: str,
    reason: str,
    score: float = 0.5,
    image_url: str | None = None,
) -> Recommendation | None:
    """Add one recommendation from somewhere else (RSS review, Telegram /add...). Skips duplicates."""
    exists = (
        await db.execute(
            select(Recommendation).where(
                (Recommendation.spotify_track_id == spotify_track_id)
                | ((Recommendation.artist_name == artist) & (Recommendation.track_name == track))
            )
        )
    ).first()
    if exists:
        return None
    rec = Recommendation(
        artist_name=artist,
        track_name=track,
        spotify_track_id=spotify_track_id,
        sources=[source],
        reason=reason,
        score=score,
        image_url=image_url,
    )
    db.add(rec)
    await db.commit()
    return rec


async def accept(db: AsyncSession, client: SpotifyClient, rec_ids: list[int], settings: Settings | None = None) -> list[Recommendation]:
    settings = settings or get_settings()
    recs = [r for i in rec_ids if (r := await db.get(Recommendation, i)) and r.status == RecStatus.PENDING]
    if not recs:
        return []
    pid = await client.ensure_playlist(
        db, "discovery_playlist_id", settings.discovery_playlist_name, "New music to try. Managed by music-habits."
    )
    await client.playlist_add(pid, [f"spotify:track:{r.spotify_track_id}" for r in recs if r.spotify_track_id])
    now = datetime.now(timezone.utc)
    for r in recs:
        r.status, r.decided_at = RecStatus.ACCEPTED.value, now
    await db.commit()
    return recs


async def reject(db: AsyncSession, rec_ids: list[int]) -> int:
    now = datetime.now(timezone.utc)
    n = 0
    for i in rec_ids:
        r = await db.get(Recommendation, i)
        if r and r.status == RecStatus.PENDING:
            r.status, r.decided_at = RecStatus.REJECTED.value, now
            n += 1
    await db.commit()
    return n


async def on_play_finished(db: AsyncSession, play: Play, client: SpotifyClient, settings: Settings | None = None) -> str | None:
    """Tracker hook: graduate or drop Discovery Inbox tracks based on how you actually listen."""
    settings = settings or get_settings()
    rec = (
        await db.execute(
            select(Recommendation).where(
                Recommendation.spotify_track_id == play.track_id, Recommendation.status == RecStatus.ACCEPTED.value
            )
        )
    ).scalar_one_or_none()
    if not rec:
        return None
    plays = (
        (await db.execute(select(Play).where(Play.track_id == play.track_id, Play.started_at >= rec.decided_at)))
        .scalars()
        .all()
    )
    completions = sum(p.outcome == PlayOutcome.COMPLETED.value for p in plays)
    skips = sum(p.is_skip and not p.in_skip_storm for p in plays)
    from app.kv import kv_get

    pid = await kv_get(db, "discovery_playlist_id")
    uri = f"spotify:track:{play.track_id}"
    if completions >= settings.graduate_after_completions:
        await client.library_save([uri])
        if pid:
            await client.playlist_remove(pid, [uri])
        rec.status = RecStatus.GRADUATED.value
    elif skips >= settings.drop_after_skips:
        if pid:
            await client.playlist_remove(pid, [uri])
        rec.status = RecStatus.DROPPED.value
    else:
        return None
    rec.decided_at = datetime.now(timezone.utc)
    await db.commit()
    return rec.status
