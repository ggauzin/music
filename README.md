# music-habits

A dashboard and backend that watch your Spotify listening in real time, learn which songs you skip without noticing and take them out of rotation, and keep bringing in new music: from recommendation APIs, from music review RSS feeds, and through a Telegram bot.

It does not have its own recommendation engine. Candidates come from **Last.fm**, **Deezer** and **ListenBrainz**, and your own listening decides what stays.

## Tempo dashboard

Start the API and open [Tempo](http://127.0.0.1:8000/). The dashboard ships with the Python package and Docker image. There is no separate frontend build.

- Explore sample listening data before signing in. Demo goals reset on reload.
- Choose **Connect** and enter the server's `API_KEY` to see your own data. The dashboard keeps the key in tab session storage and sends it in the `X-API-Key` header, including for live playback. Sign out from the account menu to clear it.
- Switch between listening time and plays over 7, 14, 30 or 90 calendar days. Hover, touch or use arrow keys to explore the chart and heatmap. Streaks and active goals always show current progress.
- Filter **History** by play outcome. In **Goals**, add a target or select a goal to edit or remove it. Enter skip limits as percentages.

## What it does

| Area | What you get |
|---|---|
| **Real-time tracking** | Polls Spotify's player every 3 s while music plays (15 s when idle). Each play is recorded as *completed*, *skipped* or *early skip* (under 30 s), along with device, context (playlist or album) and shuffle. Live updates go to your website over SSE (`/api/v1/stream`). Plays missed while the server was down are filled in from *recently played*. |
| **Subconscious-skip removal** | Each track gets a skip score: weighted, decaying over time, smoothed so that one skip is never 100%. Skips during a *skip storm* (rapid browsing) count less. Tracks above the threshold become candidates. You approve them on Telegram, or turn on `AUTO_PRUNE`. They're removed from your library and your own playlists, and copied to a "Skipped Archive" playlist. Any removal can be undone, and the restored track is then protected. |
| **Discovery loop** | Recommendations are seeded from what you've been finishing lately. Results from several APIs are merged: tracks that several sources agree on, and artists new to you, rank higher. Artists you mostly skip or keep rejecting are filtered out. Accepted tracks go to a **Discovery Inbox** playlist. Finish one twice and it's **saved to your library**; skip it twice and it's **dropped**. |
| **RSS reviews** | Ships with Pitchfork, Stereogum, The Quietus, Bandcamp Daily, NME, Clash and Gorilla vs. Bear (add your own). Each headline is parsed into artist and album, and scored against your taste: artists you play score highest, then artists similar to your favourites (via Last.fm). Relevant albums are looked up on Spotify and added as recommendations. |
| **Habit tracking** | Minutes per day, streaks, a weekday × hour heatmap, new artists and tracks per week, skip and completion rate, artist diversity (entropy), novelty and repeat ratio, listening sessions, top artists, tracks and genres. **Goals** (daily minutes, new artists per week, a skip-rate ceiling…) report progress, and Telegram sends an evening nudge and a weekly report. |
| **Skip insights** | Skip rate by hour, playlist, device and artist, which shows things like a playlist that has gone stale. |
| **Telegram bot** | Notifications (new recommendations, relevant reviews, prune candidates, inbox graduations) with inline buttons. Commands: `/now /stats /streak /goals /report /recs /discover /add /queue /skips /prune /news /feeds /addfeed`. It only answers your chat. |

## Setup

```bash
cp .env.example .env    # fill in at least API_KEY, SPOTIFY_CLIENT_ID/SECRET
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Or with Postgres: `docker compose up --build`.

1. **Spotify** — create an app at <https://developer.spotify.com/dashboard> and register `{PUBLIC_BASE_URL}/auth/spotify/callback`. For local use set both `PUBLIC_BASE_URL` and `FRONTEND_URL` to `http://127.0.0.1:8000`, then open that address, choose **Connect**, and select **Connect Spotify**. If upgrading from a standalone frontend, update the old `FRONTEND_URL` in your existing environment to point to the dashboard. Use HTTPS when hosting remotely.
2. **Telegram** (optional): create a bot with @BotFather and send it any message. Put the token and your chat id in `.env`, then call `POST /api/v1/telegram/test`. Long polling is the default, so no public URL is needed.
3. **Last.fm / ListenBrainz** (optional, but they make recommendations much better): add the keys. Deezer works without one.

Run **one** process. The tracker and scheduled jobs live inside the API process, so several workers would poll Spotify several times.

## API

Interactive docs are at `/docs`. All `/api/v1` routes need `X-API-Key` (or `?api_key=` for `EventSource`).

```
POST /api/v1/auth/spotify/authorize          return the Spotify authorization URL for the dashboard
GET  /auth/spotify/login                    connect Spotify (browser)
GET  /api/v1/auth/status                    which integrations are configured
GET  /api/v1/now-playing                    current track
GET  /api/v1/stream                         SSE: now_playing, play_finished
GET  /api/v1/plays?outcome=&before=         listening history
GET  /api/v1/stats/summary?days=7           minutes, skip rate, diversity, top artists/tracks/genres…
GET  /api/v1/stats/daily?days=30            per-day series
GET  /api/v1/stats/heatmap                  7×24 minutes grid
GET  /api/v1/stats/streaks
GET  /api/v1/goals  ·  POST /api/v1/goals {kind, target}  ·  DELETE /api/v1/goals/{id}
GET  /api/v1/recommendations?status=pending|accepted|graduated|dropped|rejected|all
POST /api/v1/recommendations/generate
POST /api/v1/recommendations/accept {ids}   → Discovery Inbox playlist
POST /api/v1/recommendations/reject {ids}
GET  /api/v1/skips/scores                   every track's skip score
GET  /api/v1/skips/candidates               tracks to remove
GET  /api/v1/skips/insights?days=30
POST /api/v1/skips/prune {dry_run: true, track_ids?, include_playlists}
GET  /api/v1/skips/removals  ·  POST /api/v1/skips/removals/{id}/restore
PUT  /api/v1/tracks/{id}/protected?protected=true
GET/POST/PATCH/DELETE /api/v1/feeds  ·  GET /api/v1/feeds/items?min_relevance=0.5  ·  POST /api/v1/feeds/refresh
POST /api/v1/jobs/{backfill|feeds|recommendations|prune|weekly_report}/run
POST /telegram/webhook                      (webhook mode only)
```

The summary and heatmap endpoints accept `calendar_days=true` to use the same local calendar dates as the daily series. Both default to rolling windows.

## Schedule (your `TIMEZONE`)

| When | Job |
|---|---|
| continuously | Spotify tracker |
| every 30 min | backfill recently played, fetch artist genres |
| every `RSS_INTERVAL_MINUTES` | refresh feeds, notify about relevant reviews |
| daily 09:00 | new recommendations → Telegram |
| daily 18:00 | prune: notify about new candidates, or remove them if `AUTO_PRUNE=true` |
| daily 20:00 | nudge if the daily-minutes goal isn't met |
| Sunday 19:00 | weekly report |

## How skips are judged

- *Early skip*: the track changed before 30 s. *Skip*: it changed before 80% of the track had played. *Completed*: otherwise. Pausing, or stopping playback entirely (closing the app), is **not** a skip.
- Score per track = Σ(weight × skip value) / (Σ weight + 1). Skip values: early 1.0, skip 0.75, completed 0. The weight halves every 45 days and is ×0.35 inside a skip storm (3+ skips within 45 s).
- A track is a candidate once it has at least `PRUNE_MIN_PLAYS` judged plays and a score of at least `PRUNE_THRESHOLD`, and it isn't protected.

## Notes on the Spotify API

This follows the 2026 Web API layout for Personal-tier (formerly Development Mode) apps:

- library changes go through `/me/library?uris=`
- playlists through `/playlists/{id}/items` and `POST /me/playlists`
- search returns at most 10 results

Spotify's own `/recommendations` and related-artists endpoints aren't available to these apps, which is one more reason discovery relies on Last.fm, Deezer and ListenBrainz. Spotify may also leave out artist genres. In that case the genre stats stay empty, and everything else still works.

## Tests

```bash
pytest
```

The tests cover the playback state machine (skips, pauses, seeks, repeat-one, ads), skip scoring and pruning, the discovery inbox loop, feed parsing (using real headlines), the Spotify endpoint shapes, Telegram auth, and the HTTP API. External services are mocked.
