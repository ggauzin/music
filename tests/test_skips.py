from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Removal, Track
from app.services import skips
from tests.conftest import add_play, track_item

NOW = datetime.now(timezone.utc)


async def seed(db):
    bad = track_item("bad", artist="Meh")
    good = track_item("good", artist="Yes")
    stormy = track_item("stormy", artist="Browse")
    for i in range(5):
        await add_play(db, bad, "early_skip", NOW - timedelta(days=i + 1))
        await add_play(db, good, "completed", NOW - timedelta(days=i + 1))
        await add_play(db, stormy, "early_skip", NOW - timedelta(days=i + 1), storm=True)
    await add_play(db, good, "early_skip", NOW - timedelta(hours=2))
    return bad, good, stormy


async def test_scores_and_candidates(db):
    await seed(db)
    scores = {s.track.id: s for s in await skips.compute_skip_scores(db)}
    assert scores["bad"].score > 0.7
    assert scores["good"].score < 0.3
    # skips during a skip spree count less but still repeated
    assert scores["stormy"].score < scores["bad"].score
    cands = [c.track.id for c in await skips.prune_candidates(db)]
    assert cands == ["bad", "stormy"] or cands == ["bad"]
    assert "good" not in cands


async def test_protected_tracks_are_never_candidates(db):
    await seed(db)
    (await db.get(Track, "bad")).protected = True
    await db.commit()
    assert "bad" not in [c.track.id for c in await skips.prune_candidates(db)]


async def test_prune_dry_run_then_real_then_restore(db, fake_spotify):
    from app.models import SpotifyAuth

    await seed(db)
    db.add(SpotifyAuth(id=1, access_token="a", refresh_token="r", expires_at=NOW + timedelta(hours=1), user_id="me"))
    await db.commit()
    fake_spotify.saved = {"spotify:track:bad"}
    fake_spotify.playlists = {"p1": ["spotify:track:bad", "spotify:track:good"]}

    plan = await skips.prune(db, fake_spotify, track_ids=["bad"], dry_run=True)
    assert plan["dry_run"] and plan["actions"][0]["remove_from"] == ["library", "spotify:playlist:p1"]
    assert fake_spotify.calls == []

    await skips.prune(db, fake_spotify, track_ids=["bad"], dry_run=False)
    assert "spotify:track:bad" not in fake_spotify.saved
    assert fake_spotify.playlists["p1"] == ["spotify:track:good"]
    assert "spotify:track:bad" in fake_spotify.playlists["managed-archive_playlist_id"]
    removals = (await db.execute(select(Removal))).scalars().all()
    assert {r.removed_from for r in removals} == {"library", "spotify:playlist:p1"}

    # already removed -> not a candidate anymore
    assert "bad" not in [c.track.id for c in await skips.prune_candidates(db)]

    lib = next(r for r in removals if r.removed_from == "library")
    await skips.restore(db, fake_spotify, lib.id)
    assert "spotify:track:bad" in fake_spotify.saved
    assert (await db.get(Track, "bad")).protected


async def test_insights(db):
    await seed(db)
    out = await skips.skip_insights(db, 30)
    assert out["plays"] == 16
    assert out["most_skipped_artists"][0]["key"] in ("Meh", "Browse")
    assert len(out["by_hour"]) >= 1
