import json
from datetime import datetime, timedelta, timezone

import httpx
import respx

from app.models import SpotifyAuth
from app.services.spotify import SpotifyClient


async def connect(db, expired: bool = False):
    db.add(
        SpotifyAuth(
            id=1,
            access_token="old",
            refresh_token="r1",
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=-5 if expired else 3600),
        )
    )
    await db.commit()


@respx.mock
async def test_refreshes_expired_token(db):
    await connect(db, expired=True)
    respx.post("https://accounts.spotify.com/api/token").mock(
        return_value=httpx.Response(200, json={"access_token": "new", "expires_in": 3600})
    )
    me = respx.get("https://api.spotify.com/v1/me").mock(return_value=httpx.Response(200, json={"id": "u"}))
    async with httpx.AsyncClient() as http:
        assert (await SpotifyClient(http=http).get("/me"))["id"] == "u"
    assert me.calls[0].request.headers["Authorization"] == "Bearer new"


@respx.mock
async def test_library_and_playlist_endpoints_use_2026_layout(db):
    await connect(db)
    put = respx.put("https://api.spotify.com/v1/me/library").mock(return_value=httpx.Response(200))
    delete = respx.delete("https://api.spotify.com/v1/me/library").mock(return_value=httpx.Response(200))
    contains = respx.get("https://api.spotify.com/v1/me/library/contains").mock(
        return_value=httpx.Response(200, json=[True] * 40)
    )
    pl_del = respx.delete("https://api.spotify.com/v1/playlists/p/items").mock(
        return_value=httpx.Response(200, json={"snapshot_id": "s"})
    )
    pl_add = respx.post("https://api.spotify.com/v1/playlists/p/items").mock(
        return_value=httpx.Response(201, json={"snapshot_id": "s"})
    )
    uris = [f"spotify:track:{i}" for i in range(45)]
    async with httpx.AsyncClient() as http:
        c = SpotifyClient(http=http)
        await c.library_save(uris)
        await c.library_remove(uris[:2])
        await c.library_contains(uris)
        await c.playlist_remove("p", uris[:2])
        await c.playlist_add("p", uris[:3])
    assert len(put.calls) == 2  # 40 + 5
    assert delete.calls[0].request.url.params["uris"] == "spotify:track:0,spotify:track:1"
    assert len(contains.calls) == 2
    assert json.loads(pl_del.calls[0].request.content) == {"items": [{"uri": "spotify:track:0"}, {"uri": "spotify:track:1"}]}
    assert json.loads(pl_add.calls[0].request.content) == {"uris": uris[:3]}


@respx.mock
async def test_retries_on_429(db, monkeypatch):
    await connect(db)
    import app.services.spotify as sp

    async def no_sleep(_):
        return None

    monkeypatch.setattr(sp.asyncio, "sleep", no_sleep)
    respx.get("https://api.spotify.com/v1/me/player").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(204)]
    )
    async with httpx.AsyncClient() as http:
        assert await SpotifyClient(http=http).currently_playing() is None


@respx.mock
async def test_saved_tracks_reads_every_page_in_order(db):
    await connect(db)
    total = 137

    def page(request):
        offset = int(request.url.params["offset"])
        items = [{"added_at": "x", "track": {"id": f"t{i}"}} for i in range(offset, min(offset + 50, total))]
        nxt = "more" if offset + 50 < total else None
        return httpx.Response(200, json={"items": items, "total": total, "next": nxt})

    route = respx.get("https://api.spotify.com/v1/me/tracks").mock(side_effect=page)
    async with httpx.AsyncClient() as http:
        rows = await SpotifyClient(http=http).saved_tracks()
    assert [r["track"]["id"] for r in rows] == [f"t{i}" for i in range(total)]
    assert route.call_count == 3
