"""Run the server: `python -m app`. Binds to HOST (default 0.0.0.0, so phones on your Wi-Fi can open it)."""

import os

import uvicorn

from app.config import get_settings
from app.net import lan_urls


def main() -> None:
    s = get_settings()
    print(f"\n  Tempo is starting on port {s.port}")
    print(f"  This computer:   http://127.0.0.1:{s.port}")
    for url in lan_urls(s.host, s.port):
        print(f"  On your network: {url}")
    print("  Connect Spotify from this computer (127.0.0.1): Spotify only allows http redirects to loopback.\n")
    os.environ["TEMPO_LISTEN_HOST"] = s.host
    uvicorn.run("app.main:app", host=s.host, port=s.port, proxy_headers=False)


if __name__ == "__main__":
    main()
