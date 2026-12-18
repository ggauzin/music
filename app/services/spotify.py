"""Spotify Web API client (Personal tier, post Feb-2026 endpoint layout).

Endpoint notes:
- library save/remove/contains use /me/library with `uris` (max 40 per call)
- playlist items live under /playlists/{id}/items, remove body is {"items": [{"uri": ...}]}
- playlists are created with POST /me/playlists
- search limit is capped at 10
- /recommendations and /artists/{id}/related-artists are not available, so discovery uses other APIs
"""

import asyncio
import base64
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db as dbmod
from app.config import Settings, get_settings
from app.kv import kv_get, kv_set
from app.models import Artist, SpotifyAuth, Track

log = logging.getLogger(__name__)

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
SCOPES = " ".join(
    [
        "user-read-playback-state",
        "user-read-currently-playing",
        "user-modify-playback-state",
        "user-read-recently-played",
        "user-top-read",
        "user-library-read",
        "user-library-modify",
        "playlist-read-private",
        "playlist-modify-private",
        "playlist-modify-public",
    ]
)


class SpotifyNotConnected(Exception):
    pass


class SpotifyError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"Spotify API {status}: {body[:300]}")
        self.status = status


def chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


class SpotifyClient:
    def __init__(self, settings: Settings | None = None, http: httpx.AsyncClient | None = None):
        self.settings = settings or get_settings()
        self.http = http or httpx.AsyncClient(timeout=15)
        self._lock = asyncio.Lock()

    # ---------- OAuth ----------
    async def authorize_url(self, db: AsyncSession) -> str:
        state = secrets.token_urlsafe(24)
        await kv_set(db, "spotify_oauth_state", state)
        query = urlencode(
            {
                "client_id": self.settings.spotify_client_id,
                "response_type": "code",
                "redirect_uri": self.settings.spotify_redirect_uri,
                "scope": SCOPES,
                "state": state,
            }
        )
        return f"{ACCOUNTS}/authorize?{query}"

    def _basic_auth(self) -> str:
        raw = f"{self.settings.spotify_client_id}:{self.settings.spotify_client_secret}".encode()
        return "Basic " + base64.b64encode(raw).decode()

    async def _token_request(self, data: dict) -> dict:
        r = await self.http.post(
            f"{ACCOUNTS}/api/token", data=data, headers={"Authorization": self._basic_auth()}
        )
        if r.status_code != 200:
            raise SpotifyError(r.status_code, r.text)
        return r.json()

    async def exchange_code(self, db: AsyncSession, code: str, state: str) -> SpotifyAuth:
        expected = await kv_get(db, "spotify_oauth_state")
        if not expected or not secrets.compare_digest(expected, state):
            raise SpotifyError(400, "OAuth state mismatch")
        tok = await self._token_request(
            {"grant_type": "authorization_code", "code": code, "redirect_uri": self.settings.spotify_redirect_uri}
        )
        auth = await db.get(SpotifyAuth, 1) or SpotifyAuth(id=1)
        auth.access_token = tok["access_token"]
        auth.refresh_token = tok["refresh_token"]
        auth.expires_at = datetime.now(timezone.utc) + timedelta(seconds=tok["expires_in"] - 60)
        auth.scope = tok.get("scope", "")
        db.add(auth)
        await db.commit()
        me = await self.get("/me")
        auth.user_id, auth.display_name = me.get("id"), me.get("display_name")
        db.add(auth)
        await db.commit()
        return auth

    async def _access_token(self) -> str:
        async with self._lock, dbmod.session_factory()() as db:
            auth = await db.get(SpotifyAuth, 1)
            if not auth:
                raise SpotifyNotConnected("Connect Spotify first via GET /auth/spotify/login")
            expires = auth.expires_at if auth.expires_at.tzinfo else auth.expires_at.replace(tzinfo=timezone.utc)
            if expires <= datetime.now(timezone.utc):
                tok = await self._token_request({"grant_type": "refresh_token", "refresh_token": auth.refresh_token})
                auth.access_token = tok["access_token"]
                auth.refresh_token = tok.get("refresh_token", auth.refresh_token)
                auth.expires_at = datetime.now(timezone.utc) + timedelta(seconds=tok["expires_in"] - 60)
                await db.commit()
            return auth.access_token

    async def _expire_token(self) -> None:
        async with dbmod.session_factory()() as db:
            auth = await db.get(SpotifyAuth, 1)
            if auth:
                auth.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                await db.commit()

    # ---------- HTTP ----------
    async def request(self, method: str, path: str, **kwargs) -> Any:
        for attempt in range(4):
            token = await self._access_token()
            r = await self.http.request(
                method, f"{API}{path}", headers={"Authorization": f"Bearer {token}"}, **kwargs
            )
            if r.status_code == 401 and attempt == 0:
                await self._expire_token()
                continue
            if r.status_code == 429:
                await asyncio.sleep(min(int(r.headers.get("Retry-After", "2")), 30))
                continue
            if r.status_code >= 500 and attempt < 3:
                await asyncio.sleep(1 + attempt)
                continue
            if r.status_code == 204 or not r.content:
                return None
            if r.status_code >= 400:
                raise SpotifyError(r.status_code, r.text)
            return r.json()
        raise SpotifyError(429, "rate limited")

    async def get(self, path: str, **params) -> Any:
        return await self.request("GET", path, params={k: v for k, v in params.items() if v is not None})

    # ---------- Playback ----------
    async def currently_playing(self) -> dict | None:
        # /me/player also returns device and shuffle state, which we want for context
        return await self.get("/me/player", additional_types="track")

    async def recently_played(self, after_ms: int | None = None, limit: int = 50) -> list[dict]:
        data = await self.get("/me/player/recently-played", limit=limit, after=after_ms)
        return (data or {}).get("items", [])

    async def add_to_queue(self, uri: str) -> None:
        await self.request("POST", "/me/player/queue", params={"uri": uri})

    async def skip_next(self) -> None:
        await self.request("POST", "/me/player/next")

    async def skip_previous(self) -> None:
        await self.request("POST", "/me/player/previous")

    async def pause(self) -> None:
        await self.request("PUT", "/me/player/pause")

    async def resume(self) -> None:
        await self.request("PUT", "/me/player/play")

    async def play_uris(self, uris: list[str], device_id: str | None = None) -> None:
        params = {"device_id": device_id} if device_id else None
        await self.request("PUT", "/me/player/play", params=params, json={"uris": uris})

    async def devices(self) -> list[dict]:
        data = await self.get("/me/player/devices")
        return (data or {}).get("devices", [])

    # ---------- Catalog ----------
    async def search_track(self, artist: str, track: str) -> dict | None:
        data = await self.get("/search", q=f"track:{track} artist:{artist}", type="track", limit=5)
        items = (data or {}).get("tracks", {}).get("items", [])
        return _best_match(items, artist, track)

    async def search_album(self, artist: str, album: str) -> dict | None:
        data = await self.get("/search", q=f"album:{album} artist:{artist}", type="album", limit=5)
        items = (data or {}).get("albums", {}).get("items", [])
        return _best_match(items, artist, album)

    async def search_albums_by_title(self, title: str) -> list[dict]:
        data = await self.get("/search", q=f'album:"{title}"', type="album", limit=10)
        return (data or {}).get("albums", {}).get("items", [])

    async def album_tracks(self, album_id: str) -> list[dict]:
        data = await self.get(f"/albums/{album_id}/tracks", limit=50)
        return (data or {}).get("items", [])

    async def artists(self, ids: list[str]) -> list[dict]:
        out: list[dict] = []
        for batch in chunks(ids, 50):
            data = await self.get("/artists", ids=",".join(batch))
            out.extend(a for a in (data or {}).get("artists", []) if a)
        return out

    async def top(self, kind: str = "artists", time_range: str = "short_term", limit: int = 50) -> list[dict]:
        data = await self.get(f"/me/top/{kind}", time_range=time_range, limit=limit)
        return (data or {}).get("items", [])

    async def track(self, track_id: str) -> dict:
        return await self.get(f"/tracks/{track_id}")

    # ---------- Library ----------
    async def _all_pages(self, path: str, max_items: int = 10_000, **params) -> list[dict]:
        """Every item of a paged endpoint. After the first page, the rest are fetched a few at a time
        in parallel: a big library is ~40 pages, which takes seconds one by one."""
        first = await self.get(path, limit=50, offset=0, **params) or {}
        items = list(first.get("items", []))
        total = min(first.get("total") or 0, max_items)
        if not first.get("next") or total <= 50:
            return items
        gate = asyncio.Semaphore(6)

        async def page(offset: int) -> list[dict]:
            async with gate:
                return (await self.get(path, limit=50, offset=offset, **params) or {}).get("items", [])

        for rows in await asyncio.gather(*(page(o) for o in range(50, total, 50))):
            items.extend(rows)
        return items

    async def saved_tracks(self, max_items: int = 10_000) -> list[dict]:
        """All Liked Songs as [{"added_at": ..., "track": {...}}], newest first."""
        out = []
        for row in await self._all_pages("/me/tracks", max_items):
            item = row.get("track") or row.get("item")
            if item and item.get("id"):
                out.append({"added_at": row.get("added_at"), "track": item})
        return out

    async def library_contains(self, uris: list[str]) -> dict[str, bool]:
        result: dict[str, bool] = {}
        for batch in chunks(uris, 40):
            flags = await self.get("/me/library/contains", uris=",".join(batch))
            result.update(zip(batch, flags or []))
        return result

    async def library_save(self, uris: list[str]) -> None:
        for batch in chunks(uris, 40):
            await self.request("PUT", "/me/library", params={"uris": ",".join(batch)})

    async def library_remove(self, uris: list[str]) -> None:
        for batch in chunks(uris, 40):
            await self.request("DELETE", "/me/library", params={"uris": ",".join(batch)})

    # ---------- Playlists ----------
    async def my_playlists(self) -> list[dict]:
        out, offset = [], 0
        while True:
            data = await self.get("/me/playlists", limit=50, offset=offset)
            items = (data or {}).get("items", [])
            out.extend(p for p in items if p)
            if not data or not data.get("next"):
                return out
            offset += 50

    async def playlist_item_uris(self, playlist_id: str) -> list[str]:
        uris = []
        for row in await self._all_pages(f"/playlists/{playlist_id}/items"):
            item = row.get("item") or row.get("track")  # "track" for older payloads
            if item and item.get("uri"):
                uris.append(item["uri"])
        return uris

    async def create_playlist(self, name: str, description: str = "", public: bool = False) -> dict:
        return await self.request(
            "POST", "/me/playlists", json={"name": name, "description": description, "public": public}
        )

    async def playlist_add(self, playlist_id: str, uris: list[str]) -> None:
        for batch in chunks(uris, 100):
            await self.request("POST", f"/playlists/{playlist_id}/items", json={"uris": batch})

    async def playlist_remove(self, playlist_id: str, uris: list[str]) -> None:
        for batch in chunks(uris, 100):
            await self.request(
                "DELETE", f"/playlists/{playlist_id}/items", json={"items": [{"uri": u} for u in batch]}
            )

    async def ensure_playlist(self, db: AsyncSession, key: str, name: str, description: str) -> str:
        """Find or create one of our managed playlists and remember its id."""
        pid = await kv_get(db, key)
        if pid:
            return pid
        for p in await self.my_playlists():
            if p.get("name") == name:
                pid = p["id"]
                break
        else:
            pid = (await self.create_playlist(name, description))["id"]
        await kv_set(db, key, pid)
        return pid


def _norm(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _best_match(items: list[dict], artist: str, title: str) -> dict | None:
    if not items:
        return None
    na, nt = _norm(artist), _norm(title)
    for it in items:
        names = [_norm(a["name"]) for a in it.get("artists", [])]
        if any(na == n or na in n or n in na for n in names if n) and (
            nt in _norm(it["name"]) or _norm(it["name"]) in nt
        ):
            return it
    return None


async def upsert_track(db: AsyncSession, item: dict, heard_at: datetime | None = None) -> Track:
    """Store a Spotify track object (and its artists) locally."""
    track = await db.get(Track, item["id"])
    if not track:
        album = item.get("album") or {}
        images = album.get("images") or []
        track = Track(
            id=item["id"],
            name=item["name"],
            album_id=album.get("id"),
            album_name=album.get("name"),
            image_url=images[0]["url"] if images else None,
            duration_ms=item.get("duration_ms") or 0,
            first_heard_at=heard_at,
        )
        artists = []
        for a in item.get("artists", []):
            if not a.get("id"):
                continue
            artist = await db.get(Artist, a["id"])
            if not artist:
                artist = Artist(id=a["id"], name=a["name"], genres=[], first_heard_at=heard_at)
                db.add(artist)
            elif heard_at and artist.first_heard_at is None:
                artist.first_heard_at = heard_at
            artists.append(artist)
        track.artists = artists
        db.add(track)
    elif heard_at and track.first_heard_at is None:
        track.first_heard_at = heard_at
        for artist in track.artists:
            if artist.first_heard_at is None:
                artist.first_heard_at = heard_at
    await db.flush()
    return track


async def refresh_artist_genres(db: AsyncSession, client: SpotifyClient) -> int:
    """Fill in genres for artists we don't have genres for yet (Spotify may omit them in Personal tier)."""
    rows = (await db.execute(select(Artist).where(Artist.genres_checked.is_(False)).limit(200))).scalars().all()
    if not rows:
        return 0
    updated = 0
    for data in await client.artists([a.id for a in rows]):
        artist = await db.get(Artist, data["id"])
        if artist and data.get("genres"):
            artist.genres = data["genres"]
            updated += 1
    for artist in rows:
        artist.genres_checked = True
    await db.commit()
    return updated


_client: SpotifyClient | None = None


def get_spotify() -> SpotifyClient:
    global _client
    if _client is None:
        _client = SpotifyClient()
    return _client


def set_spotify(client: SpotifyClient | None) -> None:
    global _client
    _client = client
