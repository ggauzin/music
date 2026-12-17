"""Music review RSS feeds: fetch, guess artist/album from each headline, score how relevant
each review is to your taste, and turn relevant albums into recommendations."""

import asyncio
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from time import mktime

import feedparser
import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models import Artist, Feed, FeedItem, Play, track_artists
from app.services.sources import LastFM
from app.services.spotify import SpotifyClient, _norm

log = logging.getLogger(__name__)

PREFIXES = re.compile(
    r"^(album (review|of the week|stream)|premature evaluation|review|reviews|lp review|ep review|"
    r"best new (music|album)|essential|record of the week|quietus review)\s*[:\-–—|]\s*",
    re.I,
)
QUOTED = re.compile(r"^(?P<artist>.+?)[,:]?\s+['‘\"“](?P<album>[^'’\"”]+)['’\"”]")
DASHED = re.compile(r"^(?P<artist>.+?)\s+[–—-]\s+['‘\"“]?(?P<album>.+?)['’\"”]?(\s+(album\s+)?review\b.*)?$", re.I)
COLON = re.compile(r"^(?P<artist>[^:]{2,80}):\s+(?P<album>.+)$")
NEW_PREFIX = re.compile(r"^new\s+(?=[A-Z0-9])")
TRAILING = re.compile(r"\s*(\(.*?\)|\[.*?\]|\s+review\b.*|\s+album review.*)$", re.I)


def parse_headline(title: str) -> tuple[str | None, str | None]:
    """'Album Review: Artist – "Album"' -> ('Artist', 'Album'). Best effort; None if unsure."""
    t = NEW_PREFIX.sub("", PREFIXES.sub("", title.strip()))
    for pattern in (QUOTED, DASHED, COLON):
        m = pattern.match(t)
        if m:
            artist = m.group("artist").strip(" '\"“”‘’–—-:,")
            album = TRAILING.sub("", m.group("album")).strip(" '\"“”‘’")
            if artist and album and len(artist) <= 100:
                return artist, album
    return None, None


GENERIC_TAGS = {"reviews", "review", "album reviews", "album of the week", "reviews / albums", "music", "news"}


def is_review(title: str, tags: list[str]) -> bool:
    """Feeds mix reviews with lists, interviews and news; only parse artist/album from reviews."""
    if not tags or "review" in title.lower() or NEW_PREFIX.match(title):
        return True
    return any("review" in t.lower() or "album" in t.lower() for t in tags)


def parse_entry(title: str, tags: list[str], summary: str, known_artists: list[str]) -> tuple[str | None, str | None]:
    if not is_review(title, tags):
        return None, None
    stripped = NEW_PREFIX.sub("", PREFIXES.sub("", title.strip()))
    # Stereogum style "Album Of The Week: King Gizzard & The Lizard Wizard Entropy": the artist is a tag
    for tag in sorted(tags, key=len, reverse=True):
        if tag.lower() in GENERIC_TAGS or len(tag) < 2:
            continue
        if stripped.lower().startswith(tag.lower() + " "):
            album = stripped[len(tag) :].strip(" '\"“”‘’–—-:,")
            if album:
                return tag, TRAILING.sub("", album)
    artist, album = parse_headline(title)
    if artist:
        return artist, album
    # Pitchfork style: the headline is just the album, the artist opens the summary
    if len(stripped.split()) <= 8 and summary:
        head = summary[:160].lower()
        for name in sorted(known_artists, key=len, reverse=True):
            if len(name) >= 3 and re.search(rf"\b{re.escape(name.lower())}\b", head):
                return name, stripped
        return None, stripped
    return None, None


def _published(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        if entry.get(key):
            return datetime.fromtimestamp(mktime(entry[key]), tz=timezone.utc)
    return None


async def seed_feeds(db: AsyncSession, settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    if (await db.execute(select(func.count()).select_from(Feed))).scalar_one():
        return
    for url in settings.rss_feeds:
        db.add(Feed(url=url))
    await db.commit()


async def download(http: httpx.AsyncClient, feed: Feed) -> httpx.Response | Exception:
    headers = {"User-Agent": "music-habits/0.1 (+rss reader)"}
    if feed.etag:
        headers["If-None-Match"] = feed.etag
    if feed.modified:
        headers["If-Modified-Since"] = feed.modified
    try:
        r = await http.get(feed.url, headers=headers, follow_redirects=True)
        if r.status_code != 304:
            r.raise_for_status()
        return r
    except httpx.HTTPError as e:
        return e


async def store_feed(db: AsyncSession, feed: Feed, r: httpx.Response | Exception, known_artists: list[str]) -> list[FeedItem]:
    feed.last_fetched_at = datetime.now(timezone.utc)
    if isinstance(r, Exception):
        feed.last_error = str(r) or type(r).__name__
        await db.commit()
        return []
    feed.last_error = None
    if r.status_code == 304:
        await db.commit()
        return []
    feed.etag, feed.modified = r.headers.get("ETag"), r.headers.get("Last-Modified")
    parsed = feedparser.parse(r.content)
    if not parsed.entries:
        feed.last_error = "no entries (is this a valid RSS/Atom feed?)"
    if not feed.name:
        feed.name = parsed.feed.get("title", feed.url)[:256]

    new_items = []
    for entry in parsed.entries:
        guid = (entry.get("id") or entry.get("link") or entry.get("title") or "")[:1024]
        if not guid:
            continue
        exists = (await db.execute(select(FeedItem.id).where(FeedItem.feed_id == feed.id, FeedItem.guid == guid))).first()
        if exists:
            continue
        title = entry.get("title", "")
        summary = re.sub(r"<[^>]+>", "", entry.get("summary", ""))[:2000]
        tags = [t.get("term") for t in entry.get("tags", []) if t.get("term")]
        artist, album = parse_entry(title, tags, summary, known_artists)
        item = FeedItem(
            feed_id=feed.id,
            guid=guid,
            title=title[:1024],
            link=entry.get("link"),
            summary=summary,
            published_at=_published(entry),
            artist_guess=artist,
            album_guess=album,
        )
        db.add(item)
        new_items.append(item)
    await db.commit()
    return new_items


async def resolve_artist_from_summary(client: SpotifyClient, item: FeedItem) -> None:
    """Album-only headline: look the album up on Spotify and keep the artist the summary names."""
    try:
        albums = await client.search_albums_by_title(item.album_guess or "")
    except Exception as e:
        log.debug("album search failed: %s", e)
        return
    head = (item.summary or "")[:200].lower()
    for alb in albums:
        if _norm(alb["name"]) != _norm(item.album_guess or ""):
            continue
        for a in alb.get("artists", []):
            if re.search(rf"\b{re.escape(a['name'].lower())}\b", head):
                item.artist_guess = a["name"]
                item.spotify_album_id = alb["id"]
                return


async def taste_profile(db: AsyncSession, days: int = 180) -> dict[str, int]:
    """normalized artist name -> number of plays in the period."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (
        await db.execute(
            select(Artist.name, func.count(Play.id))
            .join(track_artists, track_artists.c.artist_id == Artist.id)
            .join(Play, Play.track_id == track_artists.c.track_id)
            .where(Play.started_at >= since)
            .group_by(Artist.name)
        )
    ).all()
    return {_norm(name): n for name, n in rows}


async def score_item(item: FeedItem, profile: dict[str, int], all_artist_names: list[str], lastfm: LastFM | None) -> None:
    """Relevance in [0,1]: 1 for artists you play a lot, ~0.6 for artists similar to your favourites."""
    text = f"{item.title} {item.summary or ''}".lower()
    guess = _norm(item.artist_guess or "")
    if guess and guess in profile:
        plays = profile[guess]
        item.relevance = round(min(1.0, 0.6 + 0.1 * math.log1p(plays)), 3)
        item.relevance_reason = f"You played {item.artist_guess} {plays}× recently"
        return
    for name in all_artist_names:  # an artist you know is mentioned (features, comparisons...)
        if len(name) >= 4 and re.search(rf"\b{re.escape(name.lower())}\b", text):
            item.relevance = 0.45
            item.relevance_reason = f"Mentions {name}"
            break
    if item.artist_guess and lastfm and lastfm.enabled:
        try:
            similar = await lastfm.similar_artists(item.artist_guess, limit=30)
        except Exception as e:
            log.debug("lastfm similar failed: %s", e)
            return
        hits = [(n, m) for n, m in similar if _norm(n) in profile]
        if hits:
            best = max(hits, key=lambda h: h[1] * math.log1p(profile[_norm(h[0])]))
            score = round(min(0.9, 0.4 + 0.5 * best[1]), 3)
            if score > item.relevance:
                item.relevance = score
                item.relevance_reason = f"Similar to {best[0]}, which you listen to"


async def pick_album_track(client: SpotifyClient, album: dict, lastfm: LastFM | None) -> dict | None:
    tracks = await client.album_tracks(album["id"])
    if not tracks:
        return None
    if lastfm and lastfm.enabled:
        try:
            top = {_norm(t) for t in await lastfm.top_tracks(album["artists"][0]["name"], limit=10)}
            for t in tracks:
                if _norm(t["name"]) in top:
                    return t
        except Exception:
            pass
    # skip short intros
    return next((t for t in tracks if (t.get("duration_ms") or 0) > 90_000), tracks[0])


async def refresh_all(
    db: AsyncSession,
    http: httpx.AsyncClient,
    client: SpotifyClient | None,
    settings: Settings | None = None,
    min_relevance: float = 0.5,
) -> dict:
    """Fetch all feeds, score new items, and turn relevant albums into recommendations.
    Returns new items and the relevant ones (for notifications)."""
    from app.services.discovery import add_recommendation

    settings = settings or get_settings()
    await seed_feeds(db, settings)
    feeds = (await db.execute(select(Feed).where(Feed.enabled.is_(True)))).scalars().all()
    names = list((await db.execute(select(Artist.name))).scalars().all())
    # download in parallel, write to the database one feed at a time (a session is not concurrency-safe)
    responses = await asyncio.gather(*(download(http, f) for f in feeds))
    new_items: list[FeedItem] = []
    for feed, response in zip(feeds, responses):
        new_items.extend(await store_feed(db, feed, response, names))

    feed_names = {f.id: f.name or "feed" for f in feeds}
    profile = await taste_profile(db)
    lastfm = LastFM(http, settings)
    relevant = []
    for item in new_items:
        if client and item.album_guess and not item.artist_guess:
            await resolve_artist_from_summary(client, item)
        await score_item(item, profile, names, lastfm)
        if item.relevance >= min_relevance and item.artist_guess and item.album_guess and client:
            try:
                album = await client.search_album(item.artist_guess, item.album_guess)
                if album:
                    item.spotify_album_id = album["id"]
                    track = await pick_album_track(client, album, lastfm)
                    if track:
                        images = album.get("images") or []
                        await add_recommendation(
                            db,
                            artist=item.artist_guess,
                            track=track["name"],
                            spotify_track_id=track["id"],
                            source=f"rss:{feed_names.get(item.feed_id, 'feed')}",
                            reason=f"Reviewed: {item.title}. {item.relevance_reason}",
                            score=item.relevance,
                            image_url=images[0]["url"] if images else None,
                        )
            except Exception as e:
                log.warning("could not resolve %s – %s on Spotify: %s", item.artist_guess, item.album_guess, e)
        if item.relevance >= min_relevance:
            relevant.append(item)
    await db.commit()
    return {"new": new_items, "relevant": relevant}
