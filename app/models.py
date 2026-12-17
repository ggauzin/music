from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Column,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PlayOutcome(StrEnum):
    COMPLETED = "completed"
    SKIPPED = "skipped"  # skipped after the early window but before complete_ratio
    EARLY_SKIP = "early_skip"  # skipped within skip_early_ms: the strongest "I don't want this" signal
    UNKNOWN = "unknown"  # backfilled from recently-played, no progress information


class RecStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"  # added to the Discovery Inbox playlist
    REJECTED = "rejected"
    GRADUATED = "graduated"  # listened to fully enough times, saved to library
    DROPPED = "dropped"  # skipped in the inbox, removed again


track_artists = Table(
    "track_artists",
    Base.metadata,
    Column("track_id", ForeignKey("tracks.id"), primary_key=True),
    Column("artist_id", ForeignKey("artists.id"), primary_key=True),
)


class SpotifyAuth(Base):
    __tablename__ = "spotify_auth"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    access_token: Mapped[str] = mapped_column(Text)
    refresh_token: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scope: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[str | None] = mapped_column(String(128))
    display_name: Mapped[str | None] = mapped_column(String(256))


class Artist(Base):
    __tablename__ = "artists"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # Spotify id
    name: Mapped[str] = mapped_column(String(512), index=True)
    genres: Mapped[list] = mapped_column(JSON, default=list)
    genres_checked: Mapped[bool] = mapped_column(Boolean, default=False)
    first_heard_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Track(Base):
    __tablename__ = "tracks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # Spotify id
    name: Mapped[str] = mapped_column(String(512))
    album_id: Mapped[str | None] = mapped_column(String(64))
    album_name: Mapped[str | None] = mapped_column(String(512))
    image_url: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    first_heard_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    protected: Mapped[bool] = mapped_column(Boolean, default=False)  # never auto-remove
    artists: Mapped[list[Artist]] = relationship(secondary=track_artists, lazy="selectin")

    @property
    def uri(self) -> str:
        return f"spotify:track:{self.id}"

    @property
    def artist_names(self) -> str:
        return ", ".join(a.name for a in self.artists)


class Play(Base):
    __tablename__ = "plays"
    __table_args__ = (UniqueConstraint("track_id", "started_at", name="uq_play_track_start"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    track_id: Mapped[str] = mapped_column(ForeignKey("tracks.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    played_ms: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    outcome: Mapped[str] = mapped_column(String(16), index=True)
    in_skip_storm: Mapped[bool] = mapped_column(Boolean, default=False)
    context_type: Mapped[str | None] = mapped_column(String(32))  # playlist / album / artist / collection
    context_uri: Mapped[str | None] = mapped_column(String(256))
    device_name: Mapped[str | None] = mapped_column(String(256))
    shuffle: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(16), default="realtime")  # realtime / backfill
    track: Mapped[Track] = relationship(lazy="selectin")

    @property
    def is_skip(self) -> bool:
        return self.outcome in (PlayOutcome.SKIPPED, PlayOutcome.EARLY_SKIP)


class Removal(Base):
    """Audit log of tracks removed because they were skipped too often. Lets you undo."""

    __tablename__ = "removals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    track_id: Mapped[str] = mapped_column(ForeignKey("tracks.id"), index=True)
    removed_from: Mapped[str] = mapped_column(String(256))  # "library" or a playlist uri
    score: Mapped[float] = mapped_column(Float)
    removed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    track: Mapped[Track] = relationship(lazy="selectin")


class Recommendation(Base):
    __tablename__ = "recommendations"
    __table_args__ = (UniqueConstraint("artist_name", "track_name", name="uq_rec_artist_track"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    artist_name: Mapped[str] = mapped_column(String(512))
    track_name: Mapped[str] = mapped_column(String(512))
    spotify_track_id: Mapped[str | None] = mapped_column(String(64), index=True)
    image_url: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list] = mapped_column(JSON, default=list)  # ["lastfm", "deezer", "rss:Pitchfork", ...]
    reason: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default=RecStatus.PENDING, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Feed(Base):
    __tablename__ = "feeds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(1024), unique=True)
    name: Mapped[str] = mapped_column(String(256), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    etag: Mapped[str | None] = mapped_column(String(256))
    modified: Mapped[str | None] = mapped_column(String(256))
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class FeedItem(Base):
    __tablename__ = "feed_items"
    __table_args__ = (UniqueConstraint("feed_id", "guid", name="uq_feed_guid"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feed_id: Mapped[int] = mapped_column(ForeignKey("feeds.id"), index=True)
    guid: Mapped[str] = mapped_column(String(1024))
    title: Mapped[str] = mapped_column(String(1024))
    link: Mapped[str | None] = mapped_column(String(2048))
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    artist_guess: Mapped[str | None] = mapped_column(String(512))
    album_guess: Mapped[str | None] = mapped_column(String(512))
    relevance: Mapped[float] = mapped_column(Float, default=0.0)
    relevance_reason: Mapped[str | None] = mapped_column(Text)
    spotify_album_id: Mapped[str | None] = mapped_column(String(64))
    notified: Mapped[bool] = mapped_column(Boolean, default=False)
    feed: Mapped[Feed] = relationship(lazy="selectin")


class Goal(Base):
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # daily_minutes | weekly_new_artists | weekly_new_tracks | weekly_accepted_recs | max_daily_skip_rate
    kind: Mapped[str] = mapped_column(String(64))
    target: Mapped[float] = mapped_column(Float)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KV(Base):
    """Small key/value store for runtime state (playlist ids, cursors, toggles)."""

    __tablename__ = "kv"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
