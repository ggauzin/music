"""Background jobs, run as asyncio tasks inside the API process."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import db as dbmod
from app.config import get_settings
from app.kv import kv_get, kv_set
from app.models import Feed, Play, PlayOutcome
from app.services import discovery, feeds, habits, skips
from app.services.http import get_http
from app.services.sources import ListenBrainz
from app.services.spotify import SpotifyNotConnected, get_spotify, refresh_artist_genres
from app.services.telegram import bot, esc
from app.services.tracker import backfill_recently_played, tracker

log = logging.getLogger(__name__)


async def every(seconds: float, fn: Callable[[], Awaitable], initial_delay: float = 5) -> None:
    await asyncio.sleep(initial_delay)
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except SpotifyNotConnected:
            log.info("%s skipped: Spotify not connected", fn.__name__)
        except Exception:
            log.exception("job %s failed", fn.__name__)
        await asyncio.sleep(seconds)


async def daily_at(hour: int, minute: int, fn: Callable[[], Awaitable], weekday: int | None = None) -> None:
    """Run fn every day (or on one weekday, Monday=0) at a local time."""
    tz = ZoneInfo(get_settings().timezone)
    while True:
        now = datetime.now(tz)
        nxt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        while nxt <= now or (weekday is not None and nxt.weekday() != weekday):
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except SpotifyNotConnected:
            log.info("%s skipped: Spotify not connected", fn.__name__)
        except Exception:
            log.exception("job %s failed", fn.__name__)


# ---------- tracker hooks ----------
async def discovery_hook(db, play: Play) -> None:
    status = await discovery.on_play_finished(db, play, get_spotify())
    if status:
        verb = "saved to your library 💚" if status == "graduated" else "dropped from the inbox"
        await bot.send(f"<b>{esc(play.track.name)}</b> — {esc(play.track.artist_names)} {verb}")


async def listenbrainz_hook(db, play: Play) -> None:
    s = get_settings()
    if not (s.listenbrainz_submit_listens and s.listenbrainz_token):
        return
    # ListenBrainz's own rule: a listen counts after half the track or 4 minutes
    if play.outcome == PlayOutcome.COMPLETED.value or play.played_ms >= min(240_000, play.duration_ms / 2):
        await ListenBrainz(get_http(), s).submit_listen(
            play.track.artists[0].name if play.track.artists else "", play.track.name, play.track.album_name, play.started_at
        )


tracker.on_finished += [discovery_hook, listenbrainz_hook]


# ---------- jobs ----------
async def backfill_job() -> None:
    async with dbmod.session_factory()() as db:
        n = await backfill_recently_played(db, get_spotify())
        g = await refresh_artist_genres(db, get_spotify())
        if n or g:
            log.info("backfilled %d plays, genres for %d artists", n, g)


async def feeds_job() -> None:
    async with dbmod.session_factory()() as db:
        try:
            client = get_spotify()
            await client._access_token()
        except SpotifyNotConnected:
            client = None
        result = await feeds.refresh_all(db, get_http(), client)
        relevant = [i for i in result["relevant"] if not i.notified]
        if relevant:
            names = {f.id: f.name for f in (await db.execute(select(Feed))).scalars().all()}
            await bot.notify_reviews(relevant, names)
            for i in relevant:
                i.notified = True
            await db.commit()


async def recommendations_job() -> None:
    async with dbmod.session_factory()() as db:
        recs = await discovery.generate(db, get_spotify(), get_http())
        if recs:
            await bot.send(f"🌅 {len(recs)} new tracks to try today:")
            await bot.notify_recommendations(recs)


async def prune_job() -> None:
    s = get_settings()
    async with dbmod.session_factory()() as db:
        if s.auto_prune:
            result = await skips.prune(db, get_spotify(), dry_run=False)
            if result["actions"]:
                names = "\n".join(f"• {esc(a['name'])} — {esc(a['artists'])}" for a in result["actions"][:15])
                await bot.send(f"🗑 Removed {len(result['actions'])} track(s) you kept skipping:\n{names}\n(undo: /api/v1/skips/removals)")
            return
        cands = await skips.prune_candidates(db)
        notified = set(await kv_get(db, "prune_notified", []))
        fresh = [c for c in cands if c.track.id not in notified]
        if fresh:
            await bot.notify_prune_candidates(fresh)
            await kv_set(db, "prune_notified", sorted(notified | {c.track.id for c in fresh}))


async def weekly_report_job() -> None:
    async with dbmod.session_factory()() as db:
        await bot.send(esc(await habits.weekly_report(db)))


async def goal_nudge_job() -> None:
    async with dbmod.session_factory()() as db:
        pending = [g for g in await habits.goals_progress(db) if g["kind"] == "daily_minutes" and not g["met"]]
        for g in pending:
            await bot.send(f"⏰ {g['value']:g}/{g['target']:g} minutes today. Time for an album?")


def start_all() -> list[asyncio.Task]:
    s = get_settings()
    tasks = [
        asyncio.create_task(tracker.run(), name="tracker"),
        asyncio.create_task(every(30 * 60, backfill_job), name="backfill"),
        asyncio.create_task(every(s.rss_interval_minutes * 60, feeds_job, initial_delay=20), name="feeds"),
        asyncio.create_task(daily_at(9, 0, recommendations_job), name="recs"),
        asyncio.create_task(daily_at(18, 0, prune_job), name="prune"),
        asyncio.create_task(daily_at(20, 0, goal_nudge_job), name="goal-nudge"),
        asyncio.create_task(daily_at(19, 0, weekly_report_job, weekday=6), name="weekly-report"),
    ]
    if bot.enabled and s.telegram_use_polling:
        tasks.append(asyncio.create_task(bot.run_polling(), name="telegram"))
    return tasks


JOBS = {
    "backfill": backfill_job,
    "feeds": feeds_job,
    "recommendations": recommendations_job,
    "prune": prune_job,
    "weekly_report": weekly_report_job,
}
