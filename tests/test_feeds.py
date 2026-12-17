from datetime import datetime, timezone

import httpx
import pytest
import respx
from sqlalchemy import select

from app.models import Feed, FeedItem
from app.services import feeds
from tests.conftest import add_play, track_item


@pytest.mark.parametrize(
    "title,artist,album",
    [
        ("Album Review: Big Thief – 'Double Infinity'", "Big Thief", "Double Infinity"),
        ("Album Of The Week: Wednesday “Bleeds”", "Wednesday", "Bleeds"),
        ("Caroline - Caroline 2 review", "Caroline", "Caroline 2"),
        ("Fontaines D.C.: Romance", "Fontaines D.C.", "Romance"),
        ("The 50 best albums of the year", None, None),
    ],
)
def test_parse_headline(title, artist, album):
    assert feeds.parse_headline(title) == (artist, album)


RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Test Reviews</title>
<item><guid>1</guid><title>Album Review: Fav Artist – 'New Record'</title><link>https://r/1</link>
<pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate><description>Great.</description></item>
<item><guid>2</guid><title>Album Review: Stranger – 'Whatever'</title><link>https://r/2</link></item>
</channel></rss>"""


@respx.mock
async def test_refresh_scores_items_by_taste(db):
    db.add(Feed(url="https://feeds.test/rss"))
    await db.commit()
    await add_play(db, track_item("x", artist="Fav Artist"), "completed", datetime.now(timezone.utc))
    respx.get("https://feeds.test/rss").mock(return_value=httpx.Response(200, text=RSS, headers={"ETag": "v1"}))

    async with httpx.AsyncClient() as http:
        result = await feeds.refresh_all(db, http, client=None)
        assert len(result["new"]) == 2
        assert [i.artist_guess for i in result["relevant"]] == ["Fav Artist"]
        # second fetch: nothing new (dedup by guid)
        again = await feeds.refresh_all(db, http, client=None)
        assert again["new"] == []

    items = (await db.execute(select(FeedItem).order_by(FeedItem.guid))).scalars().all()
    assert items[0].relevance > 0.6 and items[1].relevance == 0
    feed = (await db.execute(select(Feed))).scalar_one()
    assert feed.name == "Test Reviews" and feed.etag == "v1"


@pytest.mark.parametrize(
    "title,tags,summary,known,expected",
    [
        # real headlines seen in the default feeds (Dec 2026)
        ("Album Of The Week: King Gizzard & The Lizard Wizard Entropy",
         ["Album Of The Week", "Reviews", "King Gizzard & The Lizard Wizard"], "", [],
         ("King Gizzard & The Lizard Wizard", "Entropy")),
        ("NikNak – Azul", ["Reviews"], "", [], ("NikNak", "Azul")),
        ("Justice – ‘Grand Theft Auto 6: Original Score’ review: vibey ’80s escapism", ["Album Reviews"], "", [],
         ("Justice", "Grand Theft Auto 6: Original Score")),
        ("new Burial – “Shy Occult” + “Laters”", [], "", [], ("Burial", "Shy Occult")),
        # Pitchfork: album-only headline, artist opens the summary
        ("Boognish Provides", ["Reviews / Albums"], "Ween continue a year of archival releases", [],
         (None, "Boognish Provides")),
        ("Boognish Provides", ["Reviews / Albums"], "Ween continue a year of archival releases", ["Ween"],
         ("Ween", "Boognish Provides")),
        # not reviews: lists and columns are left alone
        ("Junk Shop Classical on Steve Reich: Music Stories Told", ["Black Sky Thinking"], "", [], (None, None)),
        ("The Best Metal Albums of 2026", ["Best of 2026"], "", [], (None, None)),
    ],
)
def test_parse_entry_real_headlines(title, tags, summary, known, expected):
    assert feeds.parse_entry(title, tags, summary, known) == expected
