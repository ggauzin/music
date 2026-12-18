"""Find the addresses other devices on the LAN can use to reach this server."""

import os
import socket


def lan_ips() -> list[str]:
    """The address of the interface that carries normal traffic. Virtual adapters (Hyper-V, WSL, Docker)
    are left out because a phone can't reach them; we only list every address if that lookup fails."""
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; this picks the outgoing interface
            ip = s.getsockname()[0]
            if not ip.startswith(("127.", "0.")):
                return [ip]
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return [ip for ip in ips if not ip.startswith("127.")]


def listen_host() -> str:
    """The host the server really listens on. `python -m app` records it; plain `uvicorn` defaults to loopback."""
    return os.environ.get("TEMPO_LISTEN_HOST", "127.0.0.1")


def lan_urls(host: str, port: int) -> list[str]:
    if host not in ("0.0.0.0", "::", ""):
        return [] if host.startswith("127.") or host == "localhost" else [f"http://{host}:{port}"]
    return [f"http://{ip}:{port}" for ip in lan_ips()]
