import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.update(
    {
        "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp}/test.db",
        "API_KEY": "test-key",
        "ENABLE_BACKGROUND_JOBS": "false",
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "TELEGRAM_CHAT_ID": "42",
        "TELEGRAM_WEBHOOK_SECRET": "hook-secret",
        "SPOTIFY_CLIENT_ID": "cid",
        "SPOTIFY_CLIENT_SECRET": "csecret",
        "LASTFM_API_KEY": "",
        "TIMEZONE": "UTC",
    }
)

from datetime import datetime, timedelta, timezone  # noqa: E402

import pytest  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.db import Base  # noqa: E402
from app.services import spotify as spotify_mod  # noqa: E402


@pytest.fixture(autouse=True)
async def fresh_db():
    dbmod.configure(os.environ["DATABASE_URL"])
    from app import models  # noqa: F401

    async with dbmod.engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await dbmod.engine.dispose()


@pytest.fixture
async def db():
    async with dbmod.session_factory()() as session:
        yield session


def track_item(tid: str, name: str = None, artist: str = "Artist A", artist_id: str = None, duration: int = 200_000) -> dict:
    return {
        "id": tid,
        "type": "track",
        "uri": f"spotify:track:{tid}",
        "name": name or f"Song {tid}",
        "duration_ms": duration,
        "album": {"id": f"alb-{tid}", "name": f"Album {tid}", "images": [{"url": f"https://img/{tid}"}]},
        "artists": [{"id": artist_id or f"art-{artist}", "name": artist}],
    }


def snap(item: dict | None, progress: int = 0, playing: bool = True, device: str = "Laptop") -> dict:
    return {
        "item": item,
        "progress_ms": progress,
        "is_playing": playing,
        "currently_playing_type": "track" if item else "unknown",
        "device": {"name": device} if device else None,
        "context": {"type": "playlist", "uri": "spotify:playlist:p1"},
        "shuffle_state": True,
    }


class FakeSpotify:
    """Records calls instead of hitting Spotify."""

    def __init__(self, saved: set[str] | None = None, playlists: dict[str, list[str]] | None = None):
        self.saved = saved or set()
        self.playlists = playlists or {}
        self.calls: list[tuple] = []
        self.search_results: dict[tuple[str, str], dict] = {}

    async def library_contains(self, uris):
        return {u: u in self.saved for u in uris}

    async def library_remove(self, uris):
        self.calls.append(("library_remove", list(uris)))
        self.saved -= set(uris)

    async def library_save(self, uris):
        self.calls.append(("library_save", list(uris)))
        self.saved |= set(uris)

    async def my_playlists(self):
        return [
            {"id": pid, "name": f"PL {pid}", "uri": f"spotify:playlist:{pid}", "owner": {"id": "me"}}
            for pid in self.playlists
        ]

    async def playlist_item_uris(self, pid):
        return list(self.playlists.get(pid, []))

    async def playlist_remove(self, pid, uris):
        self.calls.append(("playlist_remove", pid, list(uris)))
        self.playlists[pid] = [u for u in self.playlists.get(pid, []) if u not in uris]

    async def playlist_add(self, pid, uris):
        self.calls.append(("playlist_add", pid, list(uris)))
        self.playlists.setdefault(pid, []).extend(uris)

    async def ensure_playlist(self, db, key, name, description):
        from app.kv import kv_get, kv_set

        pid = await kv_get(db, key)
        if not pid:
            pid = f"managed-{key}"
            self.playlists.setdefault(pid, [])
            await kv_set(db, key, pid)
        return pid

    async def search_track(self, artist, track):
        return self.search_results.get((artist, track))

    async def search_album(self, artist, album):
        return None

    async def top(self, kind="artists", time_range="short_term", limit=50):
        return []


@pytest.fixture
def fake_spotify():
    fake = FakeSpotify()
    spotify_mod.set_spotify(fake)
    yield fake
    spotify_mod.set_spotify(None)


async def add_play(db, item: dict, outcome: str, when: datetime | None = None, storm: bool = False, played_ms: int | None = None):
    from app.models import Play
    from app.services.spotify import upsert_track

    when = when or datetime.now(timezone.utc) - timedelta(hours=1)
    track = await upsert_track(db, item, heard_at=when)
    p = Play(
        track=track,
        track_id=track.id,
        started_at=when,
        ended_at=when + timedelta(seconds=60),
        played_ms=played_ms if played_ms is not None else (item["duration_ms"] if outcome == "completed" else 10_000),
        duration_ms=item["duration_ms"],
        outcome=outcome,
        in_skip_storm=storm,
    )
    db.add(p)
    await db.commit()
    return p
