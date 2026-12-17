import httpx

_http: httpx.AsyncClient | None = None


def get_http() -> httpx.AsyncClient:
    """Shared client for third-party APIs (Last.fm, Deezer, ListenBrainz, Telegram, RSS)."""
    global _http
    if _http is None:
        _http = httpx.AsyncClient(timeout=20, headers={"User-Agent": "music-habits/0.1"})
    return _http


def set_http(client: httpx.AsyncClient | None) -> None:
    global _http
    _http = client
