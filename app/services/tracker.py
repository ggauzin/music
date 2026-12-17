"""Real-time listening tracker.

Spotify has no push API for playback, so we poll GET /me/player every few seconds while
something is playing (slower when idle) and turn the stream of snapshots into finished
"plays", each classified as completed / skipped / early skip.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db as dbmod
from app.config import Settings, get_settings
from app.events import bus
from app.models import Play, PlayOutcome
from app.services.spotify import SpotifyClient, SpotifyNotConnected, get_spotify, upsert_track

log = logging.getLogger(__name__)

END_TOLERANCE_MS = 5_000  # within 5s of the end counts as completed
POLL_SLACK_MS = 2_500  # progress can advance a bit more than wall clock between polls


@dataclass
class CurrentPlay:
    item: dict
    started_at: datetime
    last_poll_at: datetime
    last_progress_ms: int
    is_playing: bool
    listened_ms: int = 0
    context: dict | None = None
    device_name: str | None = None
    shuffle: bool | None = None

    @property
    def duration_ms(self) -> int:
        return self.item.get("duration_ms") or 0

    def estimated_position(self, now: datetime) -> int:
        """Where the playhead was when this play ended (we only see it every few seconds)."""
        pos = self.last_progress_ms
        if self.is_playing:
            pos += int((now - self.last_poll_at).total_seconds() * 1000)
        return min(pos, self.duration_ms) if self.duration_ms else pos


@dataclass
class FinishedPlay:
    item: dict
    started_at: datetime
    ended_at: datetime
    played_ms: int
    position_ms: int
    duration_ms: int
    outcome: PlayOutcome
    context: dict | None = None
    device_name: str | None = None
    shuffle: bool | None = None


@dataclass
class PlaybackStateMachine:
    settings: Settings = field(default_factory=get_settings)
    current: CurrentPlay | None = None

    def classify(self, position_ms: int, duration_ms: int, stopped: bool = False) -> PlayOutcome:
        if duration_ms and (
            position_ms >= duration_ms * self.settings.complete_ratio or position_ms >= duration_ms - END_TOLERANCE_MS
        ):
            return PlayOutcome.COMPLETED
        if stopped:
            # Playback just stopped mid-track (closed the app, left the car...): not a rejection.
            return PlayOutcome.UNKNOWN
        if position_ms < self.settings.skip_early_ms:
            return PlayOutcome.EARLY_SKIP
        return PlayOutcome.SKIPPED

    def _finish(self, now: datetime, stopped: bool = False) -> FinishedPlay | None:
        cur = self.current
        self.current = None
        if cur is None:
            return None
        position = cur.estimated_position(now)
        listened = cur.listened_ms + (max(position - cur.last_progress_ms, 0) if cur.is_playing else 0)
        return FinishedPlay(
            item=cur.item,
            started_at=cur.started_at,
            ended_at=now,
            played_ms=listened,
            position_ms=position,
            duration_ms=cur.duration_ms,
            outcome=self.classify(position, cur.duration_ms, stopped=stopped),
            context=cur.context,
            device_name=cur.device_name,
            shuffle=cur.shuffle,
        )

    def _start(self, snap: dict, now: datetime) -> None:
        progress = snap.get("progress_ms") or 0
        self.current = CurrentPlay(
            item=snap["item"],
            started_at=now - timedelta(milliseconds=progress),
            last_poll_at=now,
            last_progress_ms=progress,
            is_playing=bool(snap.get("is_playing")),
            context=snap.get("context"),
            device_name=(snap.get("device") or {}).get("name"),
            shuffle=snap.get("shuffle_state"),
        )

    def update(self, snap: dict | None, now: datetime) -> list[FinishedPlay]:
        """Feed one /me/player snapshot. Returns the plays that ended since the last snapshot."""
        item = (snap or {}).get("item")
        trackable = (
            snap is not None
            and snap.get("currently_playing_type", "track") == "track"
            and item is not None
            and item.get("type", "track") == "track"
            and item.get("id")
            and not item.get("is_local")
        )
        finished: list[FinishedPlay] = []
        if not trackable:
            if snap is None or snap.get("device") is None:
                if done := self._finish(now, stopped=True):
                    finished.append(done)
            return finished

        cur = self.current
        progress = snap.get("progress_ms") or 0
        if cur is None:
            self._start(snap, now)
            return finished

        if item["id"] != cur.item["id"]:
            if done := self._finish(now):
                finished.append(done)
            self._start(snap, now)
            return finished

        # Same track. Detect repeat-one (jump back to the start after reaching the end).
        if progress + 10_000 < cur.last_progress_ms and cur.last_progress_ms >= cur.duration_ms - 15_000:
            cur.last_progress_ms = cur.duration_ms
            if done := self._finish(now):
                finished.append(done)
            self._start(snap, now)
            return finished

        elapsed_ms = (now - cur.last_poll_at).total_seconds() * 1000
        delta = progress - cur.last_progress_ms
        if cur.is_playing and 0 <= delta <= elapsed_ms + POLL_SLACK_MS:
            cur.listened_ms += delta  # normal playback; seeks are not counted as listening
        cur.last_progress_ms = progress
        cur.last_poll_at = now
        cur.is_playing = bool(snap.get("is_playing"))
        cur.device_name = (snap.get("device") or {}).get("name") or cur.device_name
        cur.shuffle = snap.get("shuffle_state", cur.shuffle)
        return finished

    def now_playing(self) -> dict | None:
        if not self.current:
            return None
        cur, item = self.current, self.current.item
        images = (item.get("album") or {}).get("images") or []
        return {
            "track_id": item["id"],
            "name": item["name"],
            "artists": [a["name"] for a in item.get("artists", [])],
            "album": (item.get("album") or {}).get("name"),
            "image_url": images[0]["url"] if images else None,
            "progress_ms": cur.last_progress_ms,
            "duration_ms": cur.duration_ms,
            "is_playing": cur.is_playing,
            "device": cur.device_name,
            "context_uri": (cur.context or {}).get("uri"),
        }


async def record_play(db: AsyncSession, fp: FinishedPlay, settings: Settings | None = None) -> Play:
    settings = settings or get_settings()
    track = await upsert_track(db, fp.item, heard_at=fp.started_at)
    play = Play(
        track=track,
        track_id=track.id,
        started_at=fp.started_at,
        ended_at=fp.ended_at,
        played_ms=fp.played_ms,
        duration_ms=fp.duration_ms,
        outcome=fp.outcome.value,
        context_type=(fp.context or {}).get("type"),
        context_uri=(fp.context or {}).get("uri"),
        device_name=fp.device_name,
        shuffle=fp.shuffle,
        source="realtime",
    )
    db.add(play)
    await db.flush()
    if play.is_skip:
        await mark_skip_storm(db, play, settings)
    await db.commit()
    return play


async def mark_skip_storm(db: AsyncSession, play: Play, settings: Settings) -> None:
    """Rapid-fire skipping means you're browsing for something, not rejecting each track.
    Those skips are kept but down-weighted when scoring tracks for removal."""
    window_start = play.ended_at - timedelta(seconds=settings.skip_storm_window_s)
    rows = (
        (
            await db.execute(
                select(Play).where(
                    Play.ended_at >= window_start,
                    Play.outcome.in_([PlayOutcome.SKIPPED.value, PlayOutcome.EARLY_SKIP.value]),
                )
            )
        )
        .scalars()
        .all()
    )
    if len(rows) >= settings.skip_storm_min:
        for r in rows:
            r.in_skip_storm = True


async def backfill_recently_played(db: AsyncSession, client: SpotifyClient) -> int:
    """Pick up plays made while the server was down (Spotify keeps the last 50).
    Spotify only lists tracks played for 30s+, and gives no skip information."""
    items = await client.recently_played(limit=50)
    added = 0
    for entry in items:
        item = entry.get("track")
        if not item or not item.get("id"):
            continue
        ended = datetime.fromisoformat(entry["played_at"].replace("Z", "+00:00"))
        duration = item.get("duration_ms") or 0
        started = ended - timedelta(milliseconds=duration)
        # already captured in real time? (any play of this track overlapping this window)
        exists = (
            await db.execute(
                select(Play.id).where(
                    Play.track_id == item["id"],
                    Play.started_at <= ended + timedelta(seconds=30),
                    Play.ended_at >= started - timedelta(seconds=30),
                )
            )
        ).first()
        if exists:
            continue
        await upsert_track(db, item, heard_at=started)
        ctx = entry.get("context") or {}
        db.add(
            Play(
                track_id=item["id"],
                started_at=started,
                ended_at=ended,
                played_ms=duration,
                duration_ms=duration,
                outcome=PlayOutcome.UNKNOWN.value,
                context_type=ctx.get("type"),
                context_uri=ctx.get("uri"),
                source="backfill",
            )
        )
        added += 1
    await db.commit()
    return added


class Tracker:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.machine = PlaybackStateMachine(self.settings)
        self.on_finished: list = []  # async callbacks (db, play) -> None
        self.last_error: str | None = None
        self.last_poll_at: datetime | None = None

    async def poll_once(self, client: SpotifyClient | None = None) -> list[Play]:
        client = client or get_spotify()
        snap = await client.currently_playing()
        now = datetime.now(timezone.utc)
        self.last_poll_at = now
        finished = self.machine.update(snap, now)
        plays = []
        async with dbmod.session_factory()() as db:
            for fp in finished:
                play = await record_play(db, fp, self.settings)
                plays.append(play)
                bus.publish(
                    "play_finished",
                    {
                        "track_id": play.track_id,
                        "name": fp.item["name"],
                        "artists": [a["name"] for a in fp.item.get("artists", [])],
                        "outcome": play.outcome,
                        "played_ms": play.played_ms,
                        "position_ms": fp.position_ms,
                        "duration_ms": play.duration_ms,
                    },
                )
                for cb in self.on_finished:
                    try:
                        await cb(db, play)
                    except Exception:  # a failing hook must never stop tracking
                        log.exception("on_finished hook failed")
        bus.publish("now_playing", self.machine.now_playing())
        return plays

    async def run(self) -> None:
        log.info("Spotify tracker started")
        while True:
            try:
                await self.poll_once()
                self.last_error = None
                playing = self.machine.current is not None and self.machine.current.is_playing
                await asyncio.sleep(
                    self.settings.spotify_poll_interval_playing if playing else self.settings.spotify_poll_interval_idle
                )
            except asyncio.CancelledError:
                raise
            except SpotifyNotConnected as e:
                self.last_error = str(e)
                await asyncio.sleep(30)
            except Exception as e:
                self.last_error = str(e)
                log.exception("tracker poll failed")
                await asyncio.sleep(self.settings.spotify_poll_interval_idle)


tracker = Tracker()
