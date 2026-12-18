import asyncio
import mimetypes
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.config import get_settings
from app.routers import core, habits, music, telegram, tidy

mimetypes.add_type("application/manifest+json", ".webmanifest")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_db()
    tasks = []
    if get_settings().enable_background_jobs:
        from app.jobs import start_all

        tasks = start_all()
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(
    title="music-habits",
    description="Tracks your Spotify listening in real time, finds the songs you skip without noticing, "
    "and brings in new music from Last.fm, Deezer, ListenBrainz, review RSS feeds and Telegram.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_url],
    allow_methods=["*"],
    allow_headers=["*"],
)
log = logging.getLogger("app")


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Tempo has one user, who is also its admin: say what broke instead of a bare 500."""
    log.exception("%s %s failed", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Server error: {type(exc).__name__}: {exc}"[:300]})


for r in (core.public, core.router, habits.router, music.router, tidy.router, telegram.public, telegram.router):
    app.include_router(r)

web = Path(__file__).with_name("web")
app.mount("/assets", StaticFiles(directory=web), name="assets")


@app.get("/", include_in_schema=False)
async def dashboard():
    return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})
