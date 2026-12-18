"""Find tracks you keep skipping without noticing, and take them out of rotation."""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.kv import kv_get
from app.models import Play, PlayOutcome, Removal, Track
from app.services.spotify import SpotifyClient

log = logging.getLogger(__name__)

SKIP_VALUE = {PlayOutcome.EARLY_SKIP.value: 1.0, PlayOutcome.SKIPPED.value: 0.75, PlayOutcome.COMPLETED.value: 0.0}
STORM_WEIGHT = 0.35  # skips during a skip spree count for about a third
HALF_LIFE_DAYS = 45  # older behaviour matters less
PRIOR = 1.0  # pretend each track was completed once, so 1 skip of 1 play is not 100%


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class SkipScore:
    track: Track
    score: float
    plays: int
    skips: int
    early_skips: int
    completions: int
    last_played_at: datetime
    recent_streak: int  # how many of the latest plays in a row were skips

    def as_dict(self) -> dict:
        return {
            "track_id": self.track.id,
            "name": self.track.name,
            "artists": self.track.artist_names,
            "album": self.track.album_name,
            "image_url": self.track.image_url,
            "score": round(self.score, 3),
            "plays": self.plays,
            "skips": self.skips,
            "early_skips": self.early_skips,
            "completions": self.completions,
            "recent_skip_streak": self.recent_streak,
            "last_played_at": self.last_played_at,
            "protected": self.track.protected,
        }


def score_plays(plays: list[Play], now: datetime) -> tuple[float, int]:
    """Weighted, recency-decayed skip score in [0, 1). Returns (score, number of plays counted)."""
    num = 0.0
    den = PRIOR
    counted = 0
    for p in plays:
        if p.outcome not in SKIP_VALUE:
            continue
        counted += 1
        age_days = max((now - _aware(p.ended_at)).total_seconds() / 86400, 0)
        weight = 0.5 ** (age_days / HALF_LIFE_DAYS)
        if p.in_skip_storm:
            weight *= STORM_WEIGHT
        num += weight * SKIP_VALUE[p.outcome]
        den += weight
    return num / den, counted


async def compute_skip_scores(db: AsyncSession, settings: Settings | None = None) -> list[SkipScore]:
    settings = settings or get_settings()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=settings.prune_lookback_days)
    plays = (
        (await db.execute(select(Play).where(Play.started_at >= since).order_by(Play.started_at))).scalars().all()
    )
    by_track: dict[str, list[Play]] = defaultdict(list)
    for p in plays:
        by_track[p.track_id].append(p)

    results = []
    for track_plays in by_track.values():
        score, counted = score_plays(track_plays, now)
        if counted == 0:
            continue
        streak = 0
        for p in reversed(track_plays):
            if p.outcome == PlayOutcome.UNKNOWN.value:
                continue
            if not p.is_skip:
                break
            streak += 1
        results.append(
            SkipScore(
                track=track_plays[0].track,
                score=score,
                plays=counted,
                skips=sum(p.is_skip for p in track_plays),
                early_skips=sum(p.outcome == PlayOutcome.EARLY_SKIP.value for p in track_plays),
                completions=sum(p.outcome == PlayOutcome.COMPLETED.value for p in track_plays),
                last_played_at=track_plays[-1].ended_at,
                recent_streak=streak,
            )
        )
    results.sort(key=lambda s: s.score, reverse=True)
    return results


async def prune_candidates(db: AsyncSession, settings: Settings | None = None) -> list[SkipScore]:
    settings = settings or get_settings()
    already_removed = set(
        (await db.execute(select(Removal.track_id).where(Removal.restored_at.is_(None)))).scalars().all()
    )
    return [
        s
        for s in await compute_skip_scores(db, settings)
        if s.plays >= settings.prune_min_plays
        and s.score >= settings.prune_threshold
        and not s.track.protected
        and s.track.id not in already_removed
    ]


async def _own_playlists(db: AsyncSession, client: SpotifyClient) -> list[dict]:
    """Playlists you own, except the ones this app manages."""
    from app.models import SpotifyAuth

    auth = await db.get(SpotifyAuth, 1)
    managed = {await kv_get(db, "discovery_playlist_id"), await kv_get(db, "archive_playlist_id")}
    return [
        p
        for p in await client.my_playlists()
        if (p.get("owner") or {}).get("id") == (auth.user_id if auth else None) and p["id"] not in managed
    ]


# playlist id -> (snapshot_id, track uris). A playlist's snapshot_id changes whenever it does, so
# only edited playlists are read again: "Not for me" stays quick with many playlists.
_playlist_cache: dict[str, tuple[str | None, set[str]]] = {}


async def _playlist_contents(db: AsyncSession, client: SpotifyClient) -> list[tuple[dict, set[str]]]:
    playlists = await _own_playlists(db, client)
    gate = asyncio.Semaphore(6)

    async def contents(pl: dict) -> set[str]:
        snap = pl.get("snapshot_id")
        cached = _playlist_cache.get(pl["id"])
        if snap and cached and cached[0] == snap:
            return cached[1]
        async with gate:
            uris = set(await client.playlist_item_uris(pl["id"]))
        _playlist_cache[pl["id"]] = (snap, uris)
        return uris

    return list(zip(playlists, await asyncio.gather(*(contents(pl) for pl in playlists))))


async def prune(
    db: AsyncSession,
    client: SpotifyClient,
    track_ids: list[str] | None = None,
    dry_run: bool = True,
    include_playlists: bool = True,
    settings: Settings | None = None,
) -> dict:
    """Remove skipped tracks from your library (and optionally your own playlists).

    With dry_run=True nothing changes: you get the plan back.
    """
    settings = settings or get_settings()
    candidates = await prune_candidates(db, settings)
    if track_ids is not None:
        wanted = set(track_ids)
        candidates = [c for c in candidates if c.track.id in wanted]
    if not candidates:
        return {"dry_run": dry_run, "actions": []}

    return await remove_entries(
        db, client, [c.as_dict() for c in candidates], dry_run, include_playlists, settings
    )


async def remove_entries(
    db: AsyncSession,
    client: SpotifyClient,
    entries: list[dict],
    dry_run: bool = False,
    include_playlists: bool = True,
    settings: Settings | None = None,
) -> dict:
    """Remove tracks (dicts with at least track_id and score) from Liked Songs and, optionally,
    your own playlists. Each removal is archived and recorded so it can be undone."""
    settings = settings or get_settings()
    uris = [f"spotify:track:{e['track_id']}" for e in entries]
    saved = await client.library_contains(uris)
    playlist_hits: dict[str, list[dict]] = defaultdict(list)
    if include_playlists:
        for pl, contents in await _playlist_contents(db, client):
            for uri in uris:
                if uri in contents:
                    playlist_hits[uri].append({"id": pl["id"], "name": pl["name"], "uri": pl["uri"]})

    actions = []
    for e, uri in zip(entries, uris):
        where = (["library"] if saved.get(uri) else []) + [p["uri"] for p in playlist_hits[uri]]
        actions.append({**e, "remove_from": where, "playlists": playlist_hits[uri]})

    if dry_run:
        return {"dry_run": True, "actions": actions}

    by_track = {a["track_id"]: a for a in actions}
    for a in actions:
        a["removal_ids"] = []

    async def record(track_ids: list[str], target: str) -> None:
        """Save undo records for an operation as soon as Spotify confirms it."""
        rows = [Removal(track_id=t, removed_from=target, score=by_track[t].get("score") or 0.0) for t in track_ids]
        db.add_all(rows)
        await db.commit()
        for t, r in zip(track_ids, rows):
            by_track[t]["removal_ids"].append(r.id)

    # Archive first, so nothing leaves your music before there's a copy to restore from.
    to_archive = [f"spotify:track:{a['track_id']}" for a in actions if a["remove_from"]]
    if settings.prune_archive and to_archive:
        archive_id = await client.ensure_playlist(
            db, "archive_playlist_id", settings.archive_playlist_name, "Tracks removed for being skipped. Restorable."
        )
        await client.playlist_add(archive_id, to_archive)

    try:
        unsave = [a["track_id"] for a in actions if "library" in a["remove_from"]]
        for i in range(0, len(unsave), 40):
            part = unsave[i : i + 40]
            await client.library_remove([f"spotify:track:{t}" for t in part])
            await record(part, "library")
        by_playlist: dict[str, list[str]] = defaultdict(list)
        uri_of: dict[str, str] = {}
        for a in actions:
            for p in a["playlists"]:
                by_playlist[p["id"]].append(a["track_id"])
                uri_of[p["id"]] = p["uri"]
        for pid, tids in by_playlist.items():
            await client.playlist_remove(pid, [f"spotify:track:{t}" for t in tids])
            _playlist_cache.pop(pid, None)
            await record(tids, uri_of[pid])
    finally:
        _library_changed()
    return {"dry_run": False, "actions": actions}


async def restore(db: AsyncSession, client: SpotifyClient, removal_id: int) -> Removal:
    """Undo a removal: put the track back and protect it from future pruning."""
    removal = await db.get(Removal, removal_id)
    if not removal or removal.restored_at:
        raise ValueError("Removal not found or already restored")
    uri = f"spotify:track:{removal.track_id}"
    if removal.removed_from == "library":
        await client.library_save([uri])
    else:
        await client.playlist_add(removal.removed_from.rsplit(":", 1)[-1], [uri])
    removal.restored_at = datetime.now(timezone.utc)
    removal.track.protected = True
    await db.commit()
    if removal.removed_from == "library":
        _library_changed()
    return removal


def _library_changed(removed_ids: set[str] | None = None) -> None:
    """Keep the cached Liked Songs (used by the Library page) in step with removals and restores,
    whichever path made them: the dashboard, Telegram or the nightly auto-prune."""
    from app.services.tidy import invalidate_library

    invalidate_library(removed_ids)


async def skip_insights(db: AsyncSession, days: int = 30) -> dict:
    """When and where do you skip? Useful to spot e.g. a playlist that has gone stale."""
    from app.services.habits import local

    since = datetime.now(timezone.utc) - timedelta(days=days)
    plays = (
        (
            await db.execute(
                select(Play).where(Play.started_at >= since, Play.outcome != PlayOutcome.UNKNOWN.value)
            )
        )
        .scalars()
        .all()
    )

    def rate(group: dict) -> list[dict]:
        out = [
            {"key": k, "plays": len(v), "skip_rate": round(sum(p.is_skip for p in v) / len(v), 3)}
            for k, v in group.items()
        ]
        return sorted(out, key=lambda r: (-r["skip_rate"], -r["plays"]))

    by_hour, by_context, by_artist, by_device = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for p in plays:
        by_hour[local(p.started_at).hour].append(p)
        by_context[p.context_uri or "none"].append(p)
        by_device[p.device_name or "unknown"].append(p)
        for a in p.track.artists:
            by_artist[a.name].append(p)

    total = len(plays)
    return {
        "days": days,
        "plays": total,
        "skip_rate": round(sum(p.is_skip for p in plays) / total, 3) if total else 0,
        "early_skip_rate": round(sum(p.outcome == PlayOutcome.EARLY_SKIP.value for p in plays) / total, 3)
        if total
        else 0,
        "skip_storms": sum(p.in_skip_storm for p in plays),
        "by_hour": sorted(rate(by_hour), key=lambda r: r["key"]),
        "by_context": [r for r in rate(by_context) if r["plays"] >= 5][:15],
        "by_device": rate(by_device),
        "most_skipped_artists": [r for r in rate(by_artist) if r["plays"] >= 3][:15],
    }
