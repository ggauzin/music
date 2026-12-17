"""External recommendation APIs. No home-grown recommender: we ask services that already have one.

- Last.fm: track.getSimilar / artist.getSimilar / artist.getTopTracks / artist.getTopTags (free API key)
- Deezer: related artists + artist top tracks (public, no key)
- ListenBrainz: collaborative-filtering recordings for your account (token + username), and
  optional submission of your listens so its recommendations learn from this tracker
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from app.config import Settings, get_settings

log = logging.getLogger(__name__)

LASTFM = "https://ws.audioscrobbler.com/2.0/"
DEEZER = "https://api.deezer.com"
LISTENBRAINZ = "https://api.listenbrainz.org/1"


@dataclass
class Candidate:
    artist: str
    track: str
    source: str
    score: float  # 0..1 similarity reported by the source (or a rank-based stand-in)
    seed: str = ""  # what it is similar to
    extra: dict = field(default_factory=dict)


class LastFM:
    def __init__(self, http: httpx.AsyncClient, settings: Settings | None = None):
        self.http = http
        self.key = (settings or get_settings()).lastfm_api_key

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    async def _call(self, method: str, **params) -> dict:
        r = await self.http.get(
            LASTFM, params={"method": method, "api_key": self.key, "format": "json", "autocorrect": 1, **params}
        )
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            raise RuntimeError(f"Last.fm error {data['error']}: {data.get('message')}")
        return data

    async def similar_tracks(self, artist: str, track: str, limit: int = 15) -> list[Candidate]:
        data = await self._call("track.getSimilar", artist=artist, track=track, limit=limit)
        return [
            Candidate(
                artist=t["artist"]["name"],
                track=t["name"],
                source="lastfm",
                score=float(t.get("match", 0)),
                seed=f"{artist} – {track}",
            )
            for t in data.get("similartracks", {}).get("track", [])
        ]

    async def similar_artists(self, artist: str, limit: int = 10) -> list[tuple[str, float]]:
        data = await self._call("artist.getSimilar", artist=artist, limit=limit)
        return [(a["name"], float(a.get("match", 0))) for a in data.get("similarartists", {}).get("artist", [])]

    async def top_tracks(self, artist: str, limit: int = 3) -> list[str]:
        data = await self._call("artist.getTopTracks", artist=artist, limit=limit)
        return [t["name"] for t in data.get("toptracks", {}).get("track", [])]

    async def top_tags(self, artist: str, limit: int = 5) -> list[str]:
        data = await self._call("artist.getTopTags", artist=artist)
        return [t["name"].lower() for t in data.get("toptags", {}).get("tag", [])[:limit]]


class Deezer:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    enabled = True

    async def _get(self, path: str, **params) -> dict:
        r = await self.http.get(f"{DEEZER}{path}", params=params)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and "error" in data:
            raise RuntimeError(f"Deezer error: {data['error']}")
        return data

    async def find_artist_id(self, name: str) -> int | None:
        data = await self._get("/search/artist", q=name, limit=1)
        hits = data.get("data", [])
        return hits[0]["id"] if hits else None

    async def related_tracks(self, artist: str, artists: int = 6, per_artist: int = 2) -> list[Candidate]:
        artist_id = await self.find_artist_id(artist)
        if not artist_id:
            return []
        related = (await self._get(f"/artist/{artist_id}/related", limit=artists)).get("data", [])
        out = []
        for rank, rel in enumerate(related):
            top = (await self._get(f"/artist/{rel['id']}/top", limit=per_artist)).get("data", [])
            for t in top:
                out.append(
                    Candidate(
                        artist=rel["name"],
                        track=t["title"],
                        source="deezer",
                        score=round(1 - rank / max(len(related), 1), 3),
                        seed=artist,
                    )
                )
        return out


class ListenBrainz:
    def __init__(self, http: httpx.AsyncClient, settings: Settings | None = None):
        s = settings or get_settings()
        self.http, self.token, self.user = http, s.listenbrainz_token, s.listenbrainz_username

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.user)

    def _headers(self) -> dict:
        return {"Authorization": f"Token {self.token}"}

    async def recommendations(self, count: int = 25) -> list[Candidate]:
        r = await self.http.get(
            f"{LISTENBRAINZ}/cf/recommendation/user/{self.user}/recording",
            params={"count": count},
            headers=self._headers(),
        )
        if r.status_code == 204:  # not enough listening history yet
            return []
        r.raise_for_status()
        recs = r.json().get("payload", {}).get("mbids", [])
        if not recs:
            return []
        mbids = [x["recording_mbid"] for x in recs]
        meta = await self.http.post(
            f"{LISTENBRAINZ}/metadata/recording/",
            json={"recording_mbids": mbids, "inc": "artist"},
            headers=self._headers(),
        )
        meta.raise_for_status()
        info = meta.json()
        out = []
        for rec in recs:
            m = info.get(rec["recording_mbid"]) or {}
            title = (m.get("recording") or {}).get("name")
            artist = (m.get("artist") or {}).get("name")
            if title and artist:
                out.append(
                    Candidate(artist=artist, track=title, source="listenbrainz", score=float(rec.get("score", 0.5)))
                )
        return out

    async def submit_listen(self, artist: str, track: str, album: str | None, listened_at: datetime) -> None:
        payload = {
            "listen_type": "single",
            "payload": [
                {
                    "listened_at": int(listened_at.timestamp()),
                    "track_metadata": {
                        "artist_name": artist,
                        "track_name": track,
                        **({"release_name": album} if album else {}),
                        "additional_info": {"submission_client": "music-habits", "music_service": "spotify.com"},
                    },
                }
            ],
        }
        r = await self.http.post(f"{LISTENBRAINZ}/submit-listens", json=payload, headers=self._headers())
        r.raise_for_status()
