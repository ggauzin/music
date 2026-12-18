from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_FEEDS = [
    "https://pitchfork.com/feed/feed-album-reviews/rss",
    "https://www.stereogum.com/category/reviews/feed/",
    "https://thequietus.com/feed",
    "https://daily.bandcamp.com/feed",
    "https://www.nme.com/reviews/album/feed",
    "https://www.clashmusic.com/reviews/feed/",
    "https://www.gorillavsbear.net/feed/",
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Core
    database_url: str = "sqlite+aiosqlite:///./music.db"
    api_key: str = "change-me"  # every /api route needs header X-API-Key
    public_base_url: str = "http://127.0.0.1:8000"
    frontend_url: str = "http://127.0.0.1:8000"
    timezone: str = "UTC"
    enable_background_jobs: bool = True
    host: str = "0.0.0.0"  # 0.0.0.0 = reachable from other devices on your network; 127.0.0.1 = this machine only
    port: int = 8000

    # Spotify
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_poll_interval_playing: float = 3.0
    spotify_poll_interval_idle: float = 15.0
    discovery_playlist_name: str = "Discovery Inbox"
    archive_playlist_name: str = "Skipped Archive"

    # Skip detection
    skip_early_ms: int = 30_000  # skipped before this = early skip (strong signal)
    complete_ratio: float = 0.8  # played >= 80% of a track = completed
    skip_storm_window_s: int = 45  # 3+ skips inside this window = browsing, not rejecting
    skip_storm_min: int = 3

    # Pruning of subconsciously skipped tracks
    prune_min_plays: int = 4
    prune_threshold: float = 0.7
    prune_lookback_days: int = 120
    auto_prune: bool = False  # off by default: candidates go to Telegram for approval
    prune_archive: bool = True  # copy removed tracks into the archive playlist so it can be undone

    # Discovery loop
    graduate_after_completions: int = 2  # inbox track completed N times -> saved to library
    drop_after_skips: int = 2  # inbox track skipped N times -> removed from inbox
    recs_per_run: int = 20

    # Third-party APIs (all optional)
    lastfm_api_key: str = ""
    listenbrainz_token: str = ""
    listenbrainz_username: str = ""
    listenbrainz_submit_listens: bool = False

    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""  # only this chat may talk to the bot
    telegram_webhook_secret: str = ""
    telegram_use_polling: bool = True  # False = use POST /telegram/webhook instead

    # RSS
    rss_feeds: list[str] = DEFAULT_FEEDS
    rss_interval_minutes: int = 60

    @property
    def spotify_redirect_uri(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/auth/spotify/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()
