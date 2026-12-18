import httpx
import pytest

from app.main import app
from app.services import tidy
from app.services.spotify import SpotifyError
from app.services.tracker import tracker
from tests.conftest import FakeSpotify, add_play, track_item

H = {"X-API-Key": "test-key"}


class TidySpotify(FakeSpotify):
    def __init__(self, liked: list[dict], **kw):
        super().__init__(saved={t["uri"] for t in liked}, **kw)
        self.liked = liked
        self.player_error: int | None = None

    async def saved_tracks(self, max_items=10_000):
        return [{"added_at": f"2026-0{i % 9 + 1}-01T00:00:00Z", "track": t} for i, t in enumerate(self.liked) if t["uri"] in self.saved]

    async def track(self, tid):
        return next(t for t in self.liked if t["id"] == tid)

    async def _player(self, name, *args):
        if self.player_error:
            raise SpotifyError(self.player_error, "nope")
        self.calls.append((name, *args))

    async def skip_next(self):
        await self._player("next")

    async def skip_previous(self):
        await self._player("previous")

    async def pause(self):
        await self._player("pause")

    async def resume(self):
        await self._player("play")

    async def play_uris(self, uris, device_id=None):
        await self._player("play_uris", uris)

    async def currently_playing(self):
        return {"item": self.playing} if getattr(self, "playing", None) else None


@pytest.fixture(autouse=True)
def clean_cache():
    tidy.invalidate_library()
    yield
    tidy.invalidate_library()
    tracker.machine.current = None


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


@pytest.fixture
async def spotify(db):
    from datetime import datetime, timedelta, timezone

    from app.models import SpotifyAuth
    from app.services import spotify as spotify_mod

    exp = datetime.now(timezone.utc) + timedelta(hours=1)
    db.add(SpotifyAuth(id=1, access_token="a", refresh_token="r", expires_at=exp, user_id="me"))
    await db.commit()

    liked = [track_item("a", "Loved"), track_item("b", "Meh"), track_item("c", "Never played")]
    fake = TidySpotify(liked, playlists={"p1": ["spotify:track:b", "spotify:track:a"]})
    spotify_mod.set_spotify(fake)
    yield fake
    spotify_mod.set_spotify(None)


async def test_library_merges_stats_and_sorts(client, db, spotify):
    for _ in range(3):
        await add_play(db, track_item("a", "Loved"), "completed")
    for _ in range(5):
        await add_play(db, track_item("b", "Meh"), "early_skip")

    data = (await client.get("/api/v1/library/tracks?sort=skip", headers=H)).json()
    assert data["total"] == 3
    first = data["items"][0]
    assert first["track_id"] == "b" and first["candidate"] and first["plays"] == 5 and first["skips"] == 5
    assert data["items"][-1]["track_id"] == "c" and data["items"][-1]["score"] is None

    stale = (await client.get("/api/v1/library/tracks?sort=stale", headers=H)).json()["items"]
    assert stale[0]["track_id"] == "c"  # never played comes first

    found = (await client.get("/api/v1/library/tracks?q=loved", headers=H)).json()
    assert [i["track_id"] for i in found["items"]] == ["a"]


async def test_remove_then_restore_round_trip(client, db, spotify):
    r = await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["b"]})
    assert r.status_code == 200
    removed = r.json()["removed"][0]
    assert removed["removed_from"] == ["library", "spotify:playlist:p1"]
    assert removed["playlists"] == ["PL p1"] and len(removed["removal_ids"]) == 2
    assert "spotify:track:b" not in spotify.saved and spotify.playlists["p1"] == ["spotify:track:a"]
    assert "spotify:track:b" in spotify.playlists["managed-archive_playlist_id"]

    # The library no longer lists it.
    lib = (await client.get("/api/v1/library/tracks", headers=H)).json()
    assert "b" not in [i["track_id"] for i in lib["items"]]

    removals = (await client.get("/api/v1/skips/removals", headers=H)).json()
    assert {x["removed_from"] for x in removals} == {"library", "spotify:playlist:p1"}
    assert removals[0]["image_url"] == "https://img/b"

    r = await client.post("/api/v1/removals/restore", headers=H, json={"removal_ids": removed["removal_ids"]})
    assert sorted(r.json()["restored"]) == sorted(removed["removal_ids"])
    assert "spotify:track:b" in spotify.saved and "spotify:track:b" in spotify.playlists["p1"]
    # Restoring twice is a no-op.
    r = await client.post("/api/v1/removals/restore", headers=H, json={"removal_ids": removed["removal_ids"]})
    assert r.json()["restored"] == []


async def test_remove_library_only(client, spotify):
    r = await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["b"], "include_playlists": False})
    assert r.json()["removed"][0]["removed_from"] == ["library"]
    assert "spotify:track:b" in spotify.playlists["p1"]


async def test_keep_protects_from_candidates_and_remove_overrides(client, db, spotify):
    for _ in range(5):
        await add_play(db, track_item("b", "Meh"), "early_skip")
    assert [c["track_id"] for c in (await client.get("/api/v1/skips/candidates", headers=H)).json()] == ["b"]

    assert (await client.post("/api/v1/tracks/keep", headers=H, json={"track_ids": ["b", "c"]})).json() == {"kept": 2}
    assert (await client.get("/api/v1/skips/candidates", headers=H)).json() == []
    assert (await client.get("/api/v1/plays/recent-skips", headers=H)).json() == []
    lib = {i["track_id"]: i for i in (await client.get("/api/v1/library/tracks", headers=H)).json()["items"]}
    assert lib["b"]["protected"] and not lib["b"]["candidate"] and lib["c"]["protected"]

    await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["b"]})
    from app.models import Track

    await db.refresh(await db.get(Track, "b"))
    assert not (await db.get(Track, "b")).protected


async def test_recent_skips_dedupes_and_hides_removed(client, db, spotify):
    await add_play(db, track_item("a"), "skipped")
    await add_play(db, track_item("b"), "early_skip")
    await add_play(db, track_item("b"), "early_skip")
    await add_play(db, track_item("c"), "completed")
    rows = (await client.get("/api/v1/plays/recent-skips", headers=H)).json()
    assert sorted(r["track_id"] for r in rows) == ["a", "b"]
    await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["b"]})
    rows = (await client.get("/api/v1/plays/recent-skips", headers=H)).json()
    assert [r["track_id"] for r in rows] == ["a"]


async def test_dislike_now_playing_skips_and_removes(client, spotify):
    assert (await client.post("/api/v1/now-playing/dislike", headers=H)).status_code == 409

    spotify.playing = track_item("b", "Meh")
    r = await client.post("/api/v1/now-playing/dislike", headers=H, json={"skip": True, "track_id": "b"})
    assert r.status_code == 200
    assert r.json()["removed"]["track_id"] == "b" and r.json()["skipped"]
    assert ("next",) in spotify.calls
    assert "spotify:track:b" not in spotify.saved


async def test_player_controls_and_errors(client, spotify):
    for action in ("play", "pause", "next", "previous"):
        assert (await client.post(f"/api/v1/player/{action}", headers=H)).status_code == 200
    assert (await client.post("/api/v1/player/play-track", headers=H, json={"track_id": "a"})).status_code == 200
    assert ("play_uris", ["spotify:track:a"]) in spotify.calls
    assert (await client.post("/api/v1/player/explode", headers=H)).status_code == 422

    spotify.player_error = 404
    r = await client.post("/api/v1/player/next", headers=H)
    assert r.status_code == 409 and "No active Spotify device" in r.json()["detail"]
    spotify.player_error = 403
    assert "Premium" in (await client.post("/api/v1/player/pause", headers=H)).json()["detail"]


async def test_not_connected_is_a_friendly_409(client):
    from app.services import spotify as spotify_mod

    spotify_mod.set_spotify(None)
    r = await client.get("/api/v1/library/tracks", headers=H)
    assert r.status_code == 409 and r.json()["detail"] == "Spotify is not connected yet."


async def test_no_lan_urls_when_only_listening_on_loopback(client, monkeypatch):
    monkeypatch.delenv("TEMPO_LISTEN_HOST", raising=False)
    assert (await client.get("/api/v1/auth/status", headers=H)).json()["lan_urls"] == []


async def test_status_reports_lan_and_prune_settings(client):
    s = (await client.get("/api/v1/auth/status", headers=H)).json()
    assert isinstance(s["lan_urls"], list)
    assert s["spotify_login_origin"] == "http://127.0.0.1:8000"
    assert s["prune"] == {"min_plays": 4, "threshold": 0.7}


async def test_dislike_refuses_when_the_song_already_changed(client, spotify):
    # The dashboard still shows "a", but Spotify has moved on to "b": remove nothing, skip nothing.
    spotify.playing = track_item("b", "Meh")
    r = await client.post("/api/v1/now-playing/dislike", headers=H, json={"track_id": "a"})
    assert r.status_code == 409 and "nothing was removed" in r.json()["detail"]
    assert ("next",) not in spotify.calls
    assert {"spotify:track:a", "spotify:track:b"} <= spotify.saved


async def test_partial_failure_keeps_undo_records_for_what_was_removed(client, db, spotify):
    from sqlalchemy import select

    from app.models import Removal

    async def broken_playlist_remove(pid, uris):
        raise SpotifyError(500, "playlist down")

    spotify.playlist_remove = broken_playlist_remove
    r = await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["b"]})
    assert r.status_code == 502
    # Liked Songs removal went through and was archived first, so it can still be undone.
    assert "spotify:track:b" not in spotify.saved
    assert "spotify:track:b" in spotify.playlists["managed-archive_playlist_id"]
    rows = (await db.execute(select(Removal))).scalars().all()
    assert [(x.track_id, x.removed_from) for x in rows] == [("b", "library")]


def test_lan_urls():
    from app.net import lan_urls

    assert lan_urls("127.0.0.1", 8000) == []
    assert lan_urls("192.168.1.5", 8000) == ["http://192.168.1.5:8000"]
    assert all(u.startswith("http://") and u.endswith(":8000") for u in lan_urls("0.0.0.0", 8000))


async def test_spotify_404_outside_playback_is_not_a_device_error(client, spotify):
    async def missing(tid):
        raise SpotifyError(404, "no such track")

    spotify.track = missing
    r = await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["zzz"]})
    assert r.status_code == 502 and "device" not in r.json()["detail"]


async def test_prune_and_restore_elsewhere_refresh_cached_library(client, db, spotify):
    for _ in range(5):
        await add_play(db, track_item("b", "Meh"), "early_skip")
    ids = lambda lib: [i["track_id"] for i in lib["items"]]  # noqa: E731
    assert "b" in ids((await client.get("/api/v1/library/tracks", headers=H)).json())

    r = await client.post("/api/v1/skips/prune", headers=H, json={"dry_run": False})
    assert r.status_code == 200
    assert "b" not in ids((await client.get("/api/v1/library/tracks", headers=H)).json())

    removals = (await client.get("/api/v1/skips/removals", headers=H)).json()
    lib_removal = next(x for x in removals if x["removed_from"] == "library")
    await client.post(f"/api/v1/skips/removals/{lib_removal['id']}/restore", headers=H)
    assert "b" in ids((await client.get("/api/v1/library/tracks", headers=H)).json())


async def test_dislike_local_file_is_refused(client, spotify):
    async def local():
        return {"item": {"id": None, "type": "track", "is_local": True, "uri": "spotify:local:x"}}

    spotify.currently_playing = local
    r = await client.post("/api/v1/now-playing/dislike", headers=H)
    assert r.status_code == 409 and ("next",) not in spotify.calls


async def test_keep_counts_each_track_once(client, spotify):
    r = await client.post("/api/v1/tracks/keep", headers=H, json={"track_ids": ["a", "a"]})
    assert r.json() == {"kept": 1}


async def test_status_lan_urls_use_the_port_being_served(monkeypatch):
    monkeypatch.setenv("TEMPO_LISTEN_HOST", "0.0.0.0")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t:8021") as c:
        s = (await c.get("/api/v1/auth/status", headers=H)).json()
    assert all(u.endswith(":8021") for u in s["lan_urls"])


async def test_unchanged_playlists_are_not_read_again(client, spotify):
    from app.services import skips

    skips._playlist_cache.clear()
    reads = []
    original = spotify.playlist_item_uris

    async def counted(pid):
        reads.append(pid)
        return await original(pid)

    async def playlists():
        return [{"id": "p1", "name": "PL p1", "uri": "spotify:playlist:p1", "owner": {"id": "me"}, "snapshot_id": "s1"}]

    spotify.playlist_item_uris = counted
    spotify.my_playlists = playlists
    await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["c"]})  # not in p1
    await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["c"]})
    assert reads == ["p1"]  # second removal used the cached contents (same snapshot)
    r = await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["b"]})
    assert "spotify:playlist:p1" in r.json()["removed"][0]["removed_from"]
    # Editing p1 dropped it from the cache, so the next removal reads it again.
    await client.post("/api/v1/tracks/remove", headers=H, json={"track_ids": ["a"]})
    assert reads == ["p1", "p1"]
    skips._playlist_cache.clear()


def test_missing_time_zone_database_falls_back(monkeypatch):
    from app import tz

    tz._zone.cache_clear()
    zone = tz._zone("Not/AZone")
    assert zone is not None and zone.utcoffset(None) is not None
    tz._zone.cache_clear()


async def test_unexpected_errors_say_what_broke(spotify):
    from app.services import tidy as tidy_mod

    async def boom(*a, **k):
        raise RuntimeError("database is locked")

    original = tidy_mod.library_view
    tidy_mod.library_view = boom
    try:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            r = await c.get("/api/v1/library/tracks", headers=H)
    finally:
        tidy_mod.library_view = original
    assert r.status_code == 500 and r.json()["detail"] == "Server error: RuntimeError: database is locked"
