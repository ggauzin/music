from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import get_settings
from app.models import Play, PlayOutcome
from app.services.tracker import PlaybackStateMachine, record_play
from tests.conftest import snap, track_item

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def play_through(m: PlaybackStateMachine, item: dict, start_s: float, until_ms: int, step_s: float = 3):
    """Simulate polling while a track plays from 0 to until_ms."""
    t = 0.0
    while t * 1000 <= until_ms:
        m.update(snap(item, int(t * 1000)), at(start_s + t))
        t += step_s


def test_completed_track():
    m = PlaybackStateMachine(get_settings())
    a, b = track_item("a", duration=180_000), track_item("b")
    play_through(m, a, 0, 178_000)
    done = m.update(snap(b, 500), at(180))
    assert len(done) == 1
    assert done[0].outcome == PlayOutcome.COMPLETED
    assert done[0].played_ms >= 175_000


def test_early_skip():
    m = PlaybackStateMachine(get_settings())
    a, b = track_item("a"), track_item("b")
    play_through(m, a, 0, 9_000)
    done = m.update(snap(b, 200), at(10))
    assert done[0].outcome == PlayOutcome.EARLY_SKIP
    assert 9_000 <= done[0].position_ms <= 11_000


def test_mid_skip():
    m = PlaybackStateMachine(get_settings())
    a, b = track_item("a", duration=200_000), track_item("b")
    play_through(m, a, 0, 90_000)
    done = m.update(snap(b, 0), at(92))
    assert done[0].outcome == PlayOutcome.SKIPPED


def test_stopping_playback_is_not_a_skip():
    m = PlaybackStateMachine(get_settings())
    a = track_item("a")
    play_through(m, a, 0, 20_000)
    done = m.update(None, at(25))
    assert done[0].outcome == PlayOutcome.UNKNOWN
    assert m.current is None


def test_pause_then_resume_same_track():
    m = PlaybackStateMachine(get_settings())
    a, b = track_item("a", duration=100_000), track_item("b")
    play_through(m, a, 0, 30_000)
    assert m.update(snap(a, 30_000, playing=False), at(33)) == []
    assert m.update(snap(a, 30_000, playing=False), at(600)) == []  # paused for 10 minutes
    for i in range(0, 70, 3):
        m.update(snap(a, 30_000 + i * 1000), at(600 + i))
    done = m.update(snap(b, 0), at(672))
    assert done[0].outcome == PlayOutcome.COMPLETED


def test_seek_forward_not_counted_as_listening():
    m = PlaybackStateMachine(get_settings())
    a, b = track_item("a", duration=200_000), track_item("b")
    play_through(m, a, 0, 10_000)
    m.update(snap(a, 150_000), at(12))  # jumped ahead
    done = m.update(snap(b, 0), at(14))
    assert done[0].played_ms < 20_000
    assert done[0].position_ms >= 150_000


def test_repeat_one_creates_two_plays():
    m = PlaybackStateMachine(get_settings())
    a = track_item("a", duration=60_000)
    play_through(m, a, 0, 57_000)
    done = m.update(snap(a, 1_000), at(61))
    assert len(done) == 1 and done[0].outcome == PlayOutcome.COMPLETED
    assert m.current is not None and m.current.item["id"] == "a"


def test_ads_and_podcasts_are_ignored():
    m = PlaybackStateMachine(get_settings())
    ad = {"item": None, "currently_playing_type": "ad", "is_playing": True, "device": {"name": "x"}}
    assert m.update(ad, at(0)) == []
    assert m.current is None
    ep = snap({"id": "e1", "type": "episode", "name": "Pod", "duration_ms": 1}, 0)
    assert m.update(ep, at(1)) == []
    assert m.current is None


async def test_record_play_marks_skip_storm(db):
    m = PlaybackStateMachine(get_settings())
    items = [track_item(str(i)) for i in range(5)]
    t = 0
    finished = []
    for it in items:
        m.update(snap(it, 0), at(t))
        t += 4
        finished += m.update(snap(items[(items.index(it) + 1) % 5] if it is not items[-1] else track_item("z"), 0), at(t))
        m.current = None
    for fp in finished:
        await record_play(db, fp)
    plays = (await db.execute(select(Play))).scalars().all()
    assert len(plays) == 5
    assert all(p.outcome == PlayOutcome.EARLY_SKIP.value for p in plays)
    assert sum(p.in_skip_storm for p in plays) >= 3


async def test_poll_once_records_and_runs_hooks(db, fake_spotify):
    from app.events import bus
    from app.services.tracker import Tracker

    a, b = track_item("a"), track_item("b")
    snaps = iter([snap(a, 1_000), snap(a, 4_000), snap(b, 0)])

    async def currently_playing():
        return next(snaps)

    fake_spotify.currently_playing = currently_playing
    seen = []

    async def hook(db, play):
        seen.append((play.track.name, play.track.artist_names, play.outcome))

    t = Tracker(get_settings())
    t.on_finished.append(hook)
    q = bus.subscribe()
    for _ in range(3):
        await t.poll_once(fake_spotify)
    assert seen == [("Song a", "Artist A", "early_skip")]
    events = [q.get_nowait()["type"] for _ in range(q.qsize())]
    assert "play_finished" in events and "now_playing" in events
    bus.unsubscribe(q)
