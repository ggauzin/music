from datetime import datetime, timedelta, timezone

import httpx
import respx

from app.models import Recommendation, RecStatus
from app.services import discovery
from app.services.sources import Candidate
from tests.conftest import add_play, track_item


def test_merge_prefers_agreement_and_novelty():
    cands = [
        Candidate("Known", "Hit", "lastfm", 0.5),
        Candidate("New Band", "Gem", "lastfm", 0.4),
        Candidate("new band", "GEM", "deezer", 0.4),
    ]
    merged = discovery.merge_candidates(cands, known_artists={"known"})
    assert merged[0]["track"] == "Gem"
    assert merged[0]["sources"] == {"lastfm", "deezer"}
    assert merged[0].get("new_artist")


@respx.mock
async def test_generate_uses_apis_and_filters(db, fake_spotify):
    from app.config import get_settings

    settings = get_settings().model_copy(update={"lastfm_api_key": "k"})
    fav = track_item("fav", name="Fav Song", artist="Fav Artist")
    for i in range(3):
        await add_play(db, fav, "completed", datetime.now(timezone.utc) - timedelta(days=i))

    respx.get("https://ws.audioscrobbler.com/2.0/").mock(
        return_value=httpx.Response(
            200,
            json={
                "similartracks": {
                    "track": [
                        {"name": "Fresh One", "artist": {"name": "Newcomer"}, "match": 0.9},
                        {"name": "Fav Song", "artist": {"name": "Fav Artist"}, "match": 1.0},  # already known
                    ]
                }
            },
        )
    )
    respx.get("https://api.deezer.com/search/artist").mock(return_value=httpx.Response(200, json={"data": []}))
    fake_spotify.search_results[("Newcomer", "Fresh One")] = {
        "id": "fresh",
        "name": "Fresh One",
        "artists": [{"name": "Newcomer"}],
        "album": {"images": []},
    }
    async with httpx.AsyncClient() as http:
        recs = await discovery.generate(db, fake_spotify, http, settings)
    assert [r.spotify_track_id for r in recs] == ["fresh"]
    assert "Fav Song" in recs[0].reason


async def test_inbox_graduates_and_drops(db, fake_spotify):
    keep = Recommendation(artist_name="A", track_name="Keep", spotify_track_id="keep", sources=["lastfm"])
    drop = Recommendation(artist_name="B", track_name="Drop", spotify_track_id="drop", sources=["lastfm"])
    db.add_all([keep, drop])
    await db.commit()
    await discovery.accept(db, fake_spotify, [keep.id, drop.id])
    inbox = fake_spotify.playlists["managed-discovery_playlist_id"]
    assert set(inbox) == {"spotify:track:keep", "spotify:track:drop"}

    now = datetime.now(timezone.utc) + timedelta(minutes=1)
    p = None
    for i in range(2):
        p = await add_play(db, track_item("keep"), "completed", now + timedelta(minutes=i))
        await discovery.on_play_finished(db, p, fake_spotify)
        p = await add_play(db, track_item("drop"), "early_skip", now + timedelta(minutes=i))
        await discovery.on_play_finished(db, p, fake_spotify)

    await db.refresh(keep)
    await db.refresh(drop)
    assert keep.status == RecStatus.GRADUATED.value
    assert drop.status == RecStatus.DROPPED.value
    assert "spotify:track:keep" in fake_spotify.saved
    assert fake_spotify.playlists["managed-discovery_playlist_id"] == []
