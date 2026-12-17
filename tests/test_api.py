import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from app.main import app
from app.services.http import set_http
from tests.conftest import add_play, track_item

H = {"X-API-Key": "test-key"}


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def test_requires_api_key(client):
    assert (await client.get("/api/v1/stats/summary")).status_code == 401
    assert (await client.get("/api/v1/stats/summary", headers=H)).status_code == 200
    assert (await client.get("/api/v1/stats/summary?api_key=test-key")).status_code == 200
    assert (await client.get("/health")).status_code == 200


async def test_stats_goals_and_history(client, db):
    now = datetime.now(timezone.utc)
    for d in range(3):
        await add_play(db, track_item(f"t{d}", artist=f"Art{d}"), "completed", now - timedelta(days=d, minutes=30))
    await add_play(db, track_item("s"), "early_skip", now - timedelta(minutes=5))

    s = (await client.get("/api/v1/stats/summary?days=7", headers=H)).json()
    assert s["plays"] == 4 and s["unique_artists"] == 4 and s["skip_rate"] == 0.25

    streak = (await client.get("/api/v1/stats/streaks?min_minutes=1", headers=H)).json()
    assert streak["current"] == 3

    r = await client.post("/api/v1/goals", headers=H, json={"kind": "daily_minutes", "target": 5})
    assert r.status_code == 201
    goals = (await client.get("/api/v1/goals", headers=H)).json()
    assert goals[0]["kind"] == "daily_minutes" and goals[0]["value"] > 0

    assert (await client.post("/api/v1/goals", headers=H, json={"kind": "nope", "target": 1})).status_code == 422

    hist = (await client.get("/api/v1/plays?outcome=early_skip", headers=H)).json()
    assert [p["track_id"] for p in hist] == ["s"]

    heat = (await client.get("/api/v1/stats/heatmap", headers=H)).json()
    assert len(heat["minutes"]) == 7 and len(heat["minutes"][0]) == 24

    assert len((await client.get("/api/v1/stats/daily?days=10", headers=H)).json()) == 10


async def test_feeds_crud(client):
    feeds = (await client.get("/api/v1/feeds", headers=H)).json()
    assert len(feeds) >= 5  # defaults seeded
    r = await client.post("/api/v1/feeds", headers=H, json={"url": "https://x.test/feed", "name": "X"})
    assert r.status_code == 201
    assert (await client.post("/api/v1/feeds", headers=H, json={"url": "https://x.test/feed"})).status_code == 409
    fid = r.json()["id"]
    assert (await client.patch(f"/api/v1/feeds/{fid}", headers=H, json={"enabled": False})).json()["enabled"] is False


async def test_telegram_webhook_secret_and_commands(client, db, fake_spotify):
    await add_play(db, track_item("t", artist="Someone"), "completed")
    assert (await client.post("/telegram/webhook", json={})).status_code == 401

    with respx.mock:
        route = respx.post("https://api.telegram.org/bot123:abc/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True, "result": {}})
        )
        set_http(httpx.AsyncClient())
        try:
            update = {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/stats 7"}}
            r = await client.post("/telegram/webhook", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "hook-secret"})
            assert r.status_code == 200
            sent = json.loads(route.calls[-1].request.content)
            assert "Last 7 days" in sent["text"] and sent["chat_id"] == "42"

            # strangers are ignored
            n = len(route.calls)
            stranger = {"update_id": 2, "message": {"chat": {"id": 666}, "text": "/stats"}}
            await client.post("/telegram/webhook", json=stranger, headers={"X-Telegram-Bot-Api-Secret-Token": "hook-secret"})
            assert len(route.calls) == n
        finally:
            set_http(None)


async def test_prune_endpoint_dry_run(client, db, fake_spotify):
    bad = track_item("bad")
    for i in range(5):
        await add_play(db, bad, "early_skip", datetime.now(timezone.utc) - timedelta(days=i + 1))
    fake_spotify.saved = {"spotify:track:bad"}
    cands = (await client.get("/api/v1/skips/candidates", headers=H)).json()
    assert cands[0]["track_id"] == "bad"
    plan = (await client.post("/api/v1/skips/prune", headers=H, json={})).json()
    assert plan["dry_run"] is True and plan["actions"][0]["remove_from"] == ["library"]
    assert fake_spotify.calls == []


async def test_dashboard_and_assets_are_public_but_data_is_private(client):
    page = await client.get("/")
    assert page.status_code == 200 and "Tempo" in page.text
    for filename in ("app.js", "charts.js", "demo.js", "views.js", "style.css", "dm-sans.woff2", "tempo.svg", "sunset.svg"):
        asset = await client.get("/assets/" + filename)
        assert asset.status_code == 200 and asset.content
        assert b"test-key" not in asset.content
    assert (await client.get("/api/v1/auth/status")).status_code == 401
    assert (await client.get("/api/v1/auth/status", headers=H)).json()["timezone"] == "UTC"


async def test_dashboard_starts_spotify_authorization_with_header(client):
    from urllib.parse import parse_qs, urlparse

    path = "/api/v1/auth/spotify/authorize"
    assert (await client.post(path)).status_code == 401
    response = await client.post(path, headers=H)
    assert response.status_code == 200
    url = response.json()["url"]
    assert url.startswith("https://accounts.spotify.com/authorize?")
    assert "test-key" not in url
    params = parse_qs(urlparse(url).query)
    assert params["client_id"] == ["cid"] and params["state"]


async def test_calendar_stats_match_chart_and_keep_rolling_default(client, db, monkeypatch):
    from app.services import habits

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 2, 10, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(habits, "datetime", Clock)
    now = Clock.now(timezone.utc)
    for i, hours in enumerate([1, 16]):
        await add_play(db, track_item(str(i)), "completed", now - timedelta(hours=hours))

    async def get(path):
        return (await client.get("/api/v1/stats/" + path, headers=H)).json()

    today = (await get("daily?days=1"))[0]
    assert (await get("summary?days=1"))["plays"] == 2
    summary = await get("summary?days=1&calendar_days=true")
    grid = await get("heatmap?days=1&calendar_days=true")
    assert summary["plays"] == today["plays"] == 1
    assert summary["minutes"] == today["minutes"] == sum(map(sum, grid["minutes"]))
