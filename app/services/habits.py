"""Habit tracking: listening time, streaks, discovery rate, diversity, sessions, goals."""

import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Artist, Goal, Play, PlayOutcome, Recommendation, Track

SESSION_GAP = timedelta(minutes=20)
GOAL_KINDS = {
    "daily_minutes": "Minutes listened today",
    "weekly_new_artists": "New artists discovered this week",
    "weekly_new_tracks": "New tracks heard this week",
    "weekly_accepted_recs": "Recommendations accepted this week",
    "max_daily_skip_rate": "Skip rate today (stay below)",
    "weekly_listening_days": "Days with 10+ minutes this week",
}


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def local(dt: datetime) -> datetime:
    return _aware(dt).astimezone(tz())


def start_of_local_day(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=tz()).astimezone(timezone.utc)


async def plays_between(db: AsyncSession, start: datetime, end: datetime | None = None) -> list[Play]:
    q = select(Play).where(Play.started_at >= start)
    if end:
        q = q.where(Play.started_at < end)
    return list((await db.execute(q.order_by(Play.started_at))).scalars().all())


def listened_ms(p: Play) -> int:
    return p.played_ms or 0


def entropy_diversity(counter: Counter) -> float:
    """0 = one artist only, 1 = plays spread perfectly evenly across artists."""
    total = sum(counter.values())
    if total == 0 or len(counter) < 2:
        return 0.0
    h = -sum((c / total) * math.log(c / total) for c in counter.values())
    return round(h / math.log(len(counter)), 3)


def sessions(plays: list[Play]) -> list[dict]:
    out: list[dict] = []
    for p in plays:
        start, end = _aware(p.started_at), _aware(p.ended_at)
        if out and start - out[-1]["end"] <= SESSION_GAP:
            out[-1]["end"] = max(out[-1]["end"], end)
            out[-1]["plays"] += 1
            out[-1]["ms"] += listened_ms(p)
        else:
            out.append({"start": start, "end": end, "plays": 1, "ms": listened_ms(p)})
    return out


def window_start(days: int, calendar_days: bool) -> datetime:
    if calendar_days:
        return start_of_local_day(datetime.now(tz()).date() - timedelta(days=days - 1))
    return datetime.now(timezone.utc) - timedelta(days=days)


async def summary(db: AsyncSession, days: int = 7, *, calendar_days: bool = False) -> dict:
    now = datetime.now(timezone.utc)
    start = window_start(days, calendar_days)
    plays = await plays_between(db, start)
    judged = [p for p in plays if p.outcome != PlayOutcome.UNKNOWN.value]
    artist_plays: Counter = Counter()
    track_plays: Counter = Counter()
    for p in plays:
        track_plays[p.track_id] += 1
        for a in p.track.artists:
            artist_plays[a.id] += 1

    new_artists = (
        (await db.execute(select(Artist).where(Artist.first_heard_at >= start).order_by(Artist.first_heard_at.desc())))
        .scalars()
        .all()
    )
    new_tracks = (await db.execute(select(func.count()).select_from(Track).where(Track.first_heard_at >= start))).scalar_one()
    fresh_cutoff = now - timedelta(days=30)
    fresh_plays = sum(1 for p in plays if p.track.first_heard_at and _aware(p.track.first_heard_at) >= fresh_cutoff)
    sess = sessions(plays)

    top_artists = []
    for artist_id, n in artist_plays.most_common(10):
        a = await db.get(Artist, artist_id)
        top_artists.append({"id": artist_id, "name": a.name if a else artist_id, "plays": n})
    top_tracks = []
    for track_id, n in track_plays.most_common(10):
        t = await db.get(Track, track_id)
        top_tracks.append({"id": track_id, "name": t.name, "artists": t.artist_names, "plays": n, "image_url": t.image_url})

    genres: Counter = Counter()
    for artist_id, n in artist_plays.items():
        a = await db.get(Artist, artist_id)
        for g in (a.genres if a else []) or []:
            genres[g] += n

    total_ms = sum(listened_ms(p) for p in plays)
    return {
        "days": days,
        "minutes": round(total_ms / 60000, 1),
        "avg_minutes_per_day": round(total_ms / 60000 / days, 1),
        "plays": len(plays),
        "unique_tracks": len(track_plays),
        "unique_artists": len(artist_plays),
        "new_artists": len(new_artists),
        "new_artist_names": [a.name for a in new_artists[:20]],
        "new_tracks": new_tracks,
        "skip_rate": round(sum(p.is_skip for p in judged) / len(judged), 3) if judged else None,
        "completion_rate": round(sum(p.outcome == PlayOutcome.COMPLETED.value for p in judged) / len(judged), 3)
        if judged
        else None,
        "novelty_ratio": round(fresh_plays / len(plays), 3) if plays else None,
        "repeat_ratio": round(1 - len(track_plays) / len(plays), 3) if plays else None,
        "artist_diversity": entropy_diversity(artist_plays),
        "sessions": len(sess),
        "avg_session_minutes": round(sum(s["ms"] for s in sess) / len(sess) / 60000, 1) if sess else 0,
        "top_artists": top_artists,
        "top_tracks": top_tracks,
        "top_genres": [{"genre": g, "plays": n} for g, n in genres.most_common(10)],
    }


async def daily(db: AsyncSession, days: int = 30) -> list[dict]:
    today = datetime.now(tz()).date()
    first = today - timedelta(days=days - 1)
    plays = await plays_between(db, start_of_local_day(first))
    buckets: dict[date, dict] = {
        first + timedelta(days=i): {"ms": 0, "plays": 0, "skips": 0, "judged": 0} for i in range(days)
    }
    for p in plays:
        b = buckets.get(local(p.started_at).date())
        if b is None:
            continue
        b["ms"] += listened_ms(p)
        b["plays"] += 1
        if p.outcome != PlayOutcome.UNKNOWN.value:
            b["judged"] += 1
            b["skips"] += int(p.is_skip)
    new_artists = (
        (await db.execute(select(Artist.first_heard_at).where(Artist.first_heard_at >= start_of_local_day(first))))
        .scalars()
        .all()
    )
    new_by_day = Counter(local(d).date() for d in new_artists)
    return [
        {
            "date": d.isoformat(),
            "minutes": round(b["ms"] / 60000, 1),
            "plays": b["plays"],
            "skip_rate": round(b["skips"] / b["judged"], 3) if b["judged"] else None,
            "new_artists": new_by_day.get(d, 0),
        }
        for d, b in buckets.items()
    ]


async def heatmap(db: AsyncSession, days: int = 90, *, calendar_days: bool = False) -> list[list[float]]:
    """7×24 grid of minutes listened (Monday first), in your timezone."""
    grid = [[0.0] * 24 for _ in range(7)]
    for p in await plays_between(db, window_start(days, calendar_days)):
        t = local(p.started_at)
        grid[t.weekday()][t.hour] += listened_ms(p) / 60000
    return [[round(v, 1) for v in row] for row in grid]


async def streaks(db: AsyncSession, min_minutes: float = 10, lookback_days: int = 400) -> dict:
    series = await daily(db, lookback_days)
    active = [d["minutes"] >= min_minutes for d in series]
    longest = run = 0
    for a in active:
        run = run + 1 if a else 0
        longest = max(longest, run)
    current = 0
    # today doesn't break the streak until it's over
    idx = len(active) - 1
    if not active[idx]:
        idx -= 1
    while idx >= 0 and active[idx]:
        current += 1
        idx -= 1
    return {"min_minutes": min_minutes, "current": current, "longest": longest, "listened_today": active[-1]}


async def goal_value(db: AsyncSession, kind: str) -> float:
    now_local = datetime.now(tz())
    today = now_local.date()
    week_start = start_of_local_day(today - timedelta(days=today.weekday()))
    day_start = start_of_local_day(today)
    if kind == "daily_minutes":
        return round(sum(listened_ms(p) for p in await plays_between(db, day_start)) / 60000, 1)
    if kind == "weekly_new_artists":
        return float((await db.execute(select(func.count()).select_from(Artist).where(Artist.first_heard_at >= week_start))).scalar_one())
    if kind == "weekly_new_tracks":
        return float((await db.execute(select(func.count()).select_from(Track).where(Track.first_heard_at >= week_start))).scalar_one())
    if kind == "weekly_accepted_recs":
        return float(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Recommendation)
                    .where(Recommendation.decided_at >= week_start, Recommendation.status != "rejected")
                )
            ).scalar_one()
        )
    if kind == "max_daily_skip_rate":
        judged = [p for p in await plays_between(db, day_start) if p.outcome != PlayOutcome.UNKNOWN.value]
        return round(sum(p.is_skip for p in judged) / len(judged), 3) if judged else 0.0
    if kind == "weekly_listening_days":
        series = await daily(db, today.weekday() + 1)
        return float(sum(d["minutes"] >= 10 for d in series))
    raise ValueError(f"unknown goal kind {kind}")


async def goals_progress(db: AsyncSession) -> list[dict]:
    goals = (await db.execute(select(Goal).where(Goal.active.is_(True)))).scalars().all()
    out = []
    for g in goals:
        value = await goal_value(db, g.kind)
        lower_is_better = g.kind.startswith("max_")
        met = value <= g.target if lower_is_better else value >= g.target
        progress = 1.0 if lower_is_better and met else (0.0 if lower_is_better else min(value / g.target, 1.0) if g.target else 1.0)
        out.append(
            {
                "id": g.id,
                "kind": g.kind,
                "label": GOAL_KINDS.get(g.kind, g.kind),
                "target": g.target,
                "value": value,
                "met": met,
                "progress": round(progress, 3),
            }
        )
    return out


async def weekly_report(db: AsyncSession) -> str:
    """Plain-text weekly digest, used for Telegram."""
    s = await summary(db, 7)
    st = await streaks(db)
    goals = await goals_progress(db)
    lines = [
        "🎧 Your week in music",
        f"• {s['minutes']:.0f} min over {s['plays']} plays ({s['avg_minutes_per_day']:.0f} min/day)",
        f"• {s['unique_artists']} artists, {s['new_artists']} new" + (f": {', '.join(s['new_artist_names'][:5])}" if s["new_artist_names"] else ""),
        f"• Skip rate {s['skip_rate']:.0%}" if s["skip_rate"] is not None else "• Skip rate n/a",
        f"• Diversity {s['artist_diversity']:.2f} · novelty {s['novelty_ratio'] or 0:.0%}",
        f"• Streak: {st['current']} days (best {st['longest']})",
    ]
    if s["top_artists"]:
        lines.append("Top artists: " + ", ".join(a["name"] for a in s["top_artists"][:5]))
    for g in goals:
        lines.append(f"{'✅' if g['met'] else '⬜'} {g['label']}: {g['value']:g} / {g['target']:g}")
    return "\n".join(lines)
