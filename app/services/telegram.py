"""Telegram bot: notifications plus a remote control for the whole app.

Only the chat in TELEGRAM_CHAT_ID is answered. Runs with long polling by default, or with a
webhook (POST /telegram/webhook) when TELEGRAM_USE_POLLING=false.
"""

import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app import db as dbmod
from app.config import Settings, get_settings
from app.models import Feed, FeedItem, Recommendation, RecStatus, Track
from app.services import discovery, feeds, habits, skips
from app.services.http import get_http
from app.services.spotify import SpotifyClient, get_spotify

log = logging.getLogger(__name__)

HELP = """<b>music-habits bot</b>
/now – what's playing
/stats [days] – listening summary
/streak – listening streak
/goals – goal progress
/report – weekly report
/recs – pending recommendations
/discover – fetch new recommendations now
/add artist - track – put a track in your Discovery Inbox
/queue query – add a track to the playback queue
/skips – tracks you keep skipping
/prune – remove them (asks first)
/news – reviews relevant to your taste
/feeds – list RSS feeds · /addfeed url"""


def esc(s: str | None) -> str:
    return html.escape(s or "")


class TelegramBot:
    def __init__(self, settings: Settings | None = None, http: httpx.AsyncClient | None = None):
        self.settings = settings or get_settings()
        self._http = http
        self.offset = 0

    @property
    def http(self) -> httpx.AsyncClient:
        return self._http or get_http()

    @property
    def enabled(self) -> bool:
        return bool(self.settings.telegram_bot_token and self.settings.telegram_chat_id)

    @property
    def spotify(self) -> SpotifyClient:
        return get_spotify()

    async def api(self, method: str, http_timeout: float = 20, **payload) -> dict:
        url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/{method}"
        r = await self.http.post(url, json=payload, timeout=http_timeout)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data["result"]

    async def send(self, text: str, buttons: list[list[tuple[str, str]]] | None = None, chat_id: str | None = None) -> None:
        if not self.enabled:
            return
        payload: dict = {
            "chat_id": chat_id or self.settings.telegram_chat_id,
            "text": text[:4000],
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]
            }
        try:
            await self.api("sendMessage", **payload)
        except Exception:
            log.exception("telegram send failed")

    # ---------- notifications ----------
    async def notify_recommendations(self, recs: list[Recommendation]) -> None:
        for r in recs[:5]:
            await self.send(self._rec_text(r), [[("➕ Inbox", f"rec:a:{r.id}"), ("✖️ Nope", f"rec:r:{r.id}")]])
        if len(recs) > 5:
            await self.send(f"…and {len(recs) - 5} more. /recs to see them.")

    async def notify_reviews(self, items: list[FeedItem], feed_names: dict[int, str]) -> None:
        for it in sorted(items, key=lambda i: -i.relevance)[:5]:
            await self.send(
                f"📰 <b>{esc(it.title)}</b>\n<i>{esc(feed_names.get(it.feed_id, ''))}</i> · {esc(it.relevance_reason)}\n{esc(it.link)}"
            )

    async def notify_prune_candidates(self, candidates: list[skips.SkipScore]) -> None:
        if not candidates:
            return
        await self.send(f"🙉 You keep skipping {len(candidates)} track(s) without noticing:")
        for c in candidates[:8]:
            await self.send(
                self._skip_text(c), [[("🗑 Remove", f"skip:rm:{c.track.id}"), ("💚 Keep", f"skip:keep:{c.track.id}")]]
            )

    @staticmethod
    def _rec_text(r: Recommendation) -> str:
        link = f"https://open.spotify.com/track/{r.spotify_track_id}" if r.spotify_track_id else ""
        return f"🎵 <b>{esc(r.track_name)}</b> — {esc(r.artist_name)}\n<i>{esc(r.reason)}</i>\n{link}"

    @staticmethod
    def _skip_text(c: skips.SkipScore) -> str:
        return (
            f"<b>{esc(c.track.name)}</b> — {esc(c.track.artist_names)}\n"
            f"skipped {c.skips}/{c.plays} plays ({c.early_skips} in the first 30s), score {c.score:.2f}"
        )

    # ---------- incoming ----------
    async def handle_update(self, update: dict) -> None:
        if cq := update.get("callback_query"):
            chat_id = str(((cq.get("message") or {}).get("chat") or {}).get("id", ""))
            if chat_id != str(self.settings.telegram_chat_id):
                return
            reply = await self.handle_callback(cq.get("data", ""))
            try:
                await self.api("answerCallbackQuery", callback_query_id=cq["id"], text=reply[:190])
            except Exception:
                log.debug("answerCallbackQuery failed", exc_info=True)
            return
        msg = update.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not text:
            return
        if chat_id != str(self.settings.telegram_chat_id):
            log.warning("ignoring Telegram message from unknown chat %s", chat_id)
            return
        command, _, arg = text.partition(" ")
        command = command.split("@")[0].lower()
        try:
            await self.handle_command(command, arg.strip())
        except Exception as e:
            log.exception("command %s failed", command)
            await self.send(f"⚠️ {esc(str(e))[:500]}")

    async def handle_command(self, command: str, arg: str) -> None:
        sf = dbmod.session_factory()
        async with sf() as db:
            if command in ("/start", "/help"):
                await self.send(HELP + f"\n\nYour chat id: <code>{esc(self.settings.telegram_chat_id)}</code>")
            elif command == "/now":
                from app.services.tracker import tracker

                np = tracker.machine.now_playing()
                if not np:
                    await self.send("Nothing playing right now.")
                else:
                    await self.send(
                        f"{'▶️' if np['is_playing'] else '⏸'} <b>{esc(np['name'])}</b> — {esc(', '.join(np['artists']))}\n"
                        f"{np['progress_ms'] // 60000}:{np['progress_ms'] // 1000 % 60:02d} / "
                        f"{np['duration_ms'] // 60000}:{np['duration_ms'] // 1000 % 60:02d} on {esc(np['device'])}"
                    )
            elif command == "/stats":
                days = int(arg) if arg.isdigit() else 7
                s = await habits.summary(db, days)
                skip = f"{s['skip_rate']:.0%}" if s["skip_rate"] is not None else "n/a"
                await self.send(
                    f"📊 <b>Last {days} days</b>\n{s['minutes']:.0f} min · {s['plays']} plays · skip rate {skip}\n"
                    f"{s['unique_artists']} artists ({s['new_artists']} new) · diversity {s['artist_diversity']:.2f}\n"
                    + "Top: " + esc(", ".join(a["name"] for a in s["top_artists"][:5]))
                )
            elif command == "/streak":
                st = await habits.streaks(db)
                await self.send(f"🔥 {st['current']}-day streak (best {st['longest']}). Today: {'✅' if st['listened_today'] else 'not yet'}")
            elif command == "/goals":
                goals = await habits.goals_progress(db)
                await self.send(
                    "\n".join(f"{'✅' if g['met'] else '⬜'} {esc(g['label'])}: {g['value']:g} / {g['target']:g}" for g in goals)
                    or "No goals yet. Create them with POST /api/v1/goals."
                )
            elif command == "/report":
                await self.send(esc(await habits.weekly_report(db)))
            elif command == "/recs":
                recs = (
                    (
                        await db.execute(
                            select(Recommendation)
                            .where(Recommendation.status == RecStatus.PENDING.value)
                            .order_by(Recommendation.score.desc())
                            .limit(8)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not recs:
                    await self.send("No pending recommendations. Try /discover.")
                await self.notify_recommendations(list(recs))
            elif command == "/discover":
                await self.send("🔎 Looking for new music…")
                recs = await discovery.generate(db, self.spotify, self.http)
                await self.send(f"Found {len(recs)} new tracks.") if recs else await self.send("Nothing new found right now.")
                await self.notify_recommendations(recs)
            elif command == "/add":
                artist, sep, track = arg.partition(" - ")
                if not sep:
                    await self.send("Usage: /add artist - track")
                    return
                hit = await self.spotify.search_track(artist.strip(), track.strip())
                if not hit:
                    await self.send("Couldn't find that on Spotify.")
                    return
                rec = await discovery.add_recommendation(
                    db, hit["artists"][0]["name"], hit["name"], hit["id"], "telegram", "Added by you from Telegram", 1.0
                )
                if rec:
                    await discovery.accept(db, self.spotify, [rec.id])
                await self.send(f"➕ <b>{esc(hit['name'])}</b> — {esc(hit['artists'][0]['name'])} is in your Discovery Inbox.")
            elif command == "/queue":
                data = await self.spotify.get("/search", q=arg, type="track", limit=1)
                items = (data or {}).get("tracks", {}).get("items", [])
                if not items:
                    await self.send("No match.")
                    return
                await self.spotify.add_to_queue(items[0]["uri"])
                await self.send(f"⏭ Queued <b>{esc(items[0]['name'])}</b> — {esc(items[0]['artists'][0]['name'])}")
            elif command == "/skips":
                cands = await skips.prune_candidates(db)
                if not cands:
                    await self.send("No subconscious skips detected. 🎉")
                await self.notify_prune_candidates(cands)
            elif command == "/prune":
                plan = await skips.prune(db, self.spotify, dry_run=True)
                if not plan["actions"]:
                    await self.send("Nothing to prune.")
                    return
                lines = [f"• {esc(a['name'])} — {esc(a['artists'])} ({len(a['remove_from'])} place(s))" for a in plan["actions"][:20]]
                await self.send("Will remove:\n" + "\n".join(lines), [[("🗑 Remove all", "prune:all"), ("Cancel", "noop")]])
            elif command == "/news":
                since = datetime.now(timezone.utc) - timedelta(days=7)
                items = (
                    (
                        await db.execute(
                            select(FeedItem)
                            .where(FeedItem.published_at >= since, FeedItem.relevance > 0)
                            .order_by(FeedItem.relevance.desc())
                            .limit(8)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not items:
                    await self.send("No relevant reviews this week.")
                names = {f.id: f.name for f in (await db.execute(select(Feed))).scalars().all()}
                await self.notify_reviews(list(items), names)
            elif command == "/feeds":
                rows = (await db.execute(select(Feed))).scalars().all()
                await self.send("\n".join(f"{'✅' if f.enabled else '⏸'} {esc(f.name or f.url)}" for f in rows) or "No feeds.")
            elif command == "/addfeed":
                if not arg.startswith("http"):
                    await self.send("Usage: /addfeed https://example.com/feed")
                    return
                db.add(Feed(url=arg))
                await db.commit()
                await self.send("Feed added. It will be read on the next refresh.")
            else:
                await self.send("Unknown command.\n\n" + HELP)

    async def handle_callback(self, data: str) -> str:
        sf = dbmod.session_factory()
        async with sf() as db:
            parts = data.split(":")
            if parts[0] == "rec" and len(parts) == 3:
                rec_id = int(parts[2])
                if parts[1] == "a":
                    done = await discovery.accept(db, self.spotify, [rec_id])
                    return "Added to Discovery Inbox" if done else "Already handled"
                await discovery.reject(db, [rec_id])
                return "Got it, not for you"
            if parts[0] == "skip" and len(parts) == 3:
                track = await db.get(Track, parts[2])
                if not track:
                    return "Unknown track"
                if parts[1] == "keep":
                    track.protected = True
                    await db.commit()
                    return "Kept, and protected from future pruning"
                result = await skips.prune(db, self.spotify, track_ids=[track.id], dry_run=False)
                return "Removed" if result["actions"] else "Nothing to remove"
            if data == "prune:all":
                result = await skips.prune(db, self.spotify, dry_run=False)
                return f"Removed {len(result['actions'])} track(s)"
            return "OK"

    async def run_polling(self) -> None:
        if not self.enabled:
            return
        try:
            await self.api("deleteWebhook")
        except Exception:
            log.warning("could not delete Telegram webhook", exc_info=True)
        log.info("Telegram polling started")
        while True:
            try:
                updates = await self.api("getUpdates", http_timeout=40, offset=self.offset, timeout=30)
                for u in updates:
                    self.offset = u["update_id"] + 1
                    await self.handle_update(u)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("telegram polling error")
                await asyncio.sleep(5)


bot = TelegramBot()
