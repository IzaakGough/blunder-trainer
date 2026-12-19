from datetime import datetime

from sqlalchemy import (
    ARRAY,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.db import Base

# Single-user for now: the baseline migration seeds this user, and everything
# defaults to it until real multi-user auth exists.
DEFAULT_USER_ID = 1


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    lichess_username: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserOwnedMixin:
    """Every user-data table carries `user_id` so multi-user is a later switch, not a rewrite."""

    @declared_attr
    def user_id(cls) -> Mapped[int]:  # noqa: N805
        return mapped_column(
            ForeignKey("users.id", ondelete="CASCADE"), index=True, default=DEFAULT_USER_ID
        )


class Game(UserOwnedMixin, Base):
    """An imported game, normalised by a source-agnostic `GameImporter`."""

    __tablename__ = "games"
    __table_args__ = (UniqueConstraint("user_id", "source", "external_id"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(255))
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    variant: Mapped[str] = mapped_column(String(32))
    speed: Mapped[str] = mapped_column(String(16))
    rated: Mapped[bool]
    time_control: Mapped[str] = mapped_column(String(32))
    base_seconds: Mapped[int | None]
    increment_seconds: Mapped[int | None]
    my_color: Mapped[str] = mapped_column(String(5))
    my_name: Mapped[str] = mapped_column(String(64))
    opponent_name: Mapped[str] = mapped_column(String(64))
    my_rating: Mapped[int | None]
    opponent_rating: Mapped[int | None]
    result: Mapped[str] = mapped_column(String(8))
    outcome: Mapped[str] = mapped_column(String(4))
    pgn: Mapped[str] = mapped_column(Text)
    # clocks[i] = seconds left on the mover's clock right after ply i+1 (NULL if unknown).
    clocks: Mapped[list[float | None]] = mapped_column(ARRAY(Float))
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ImportSettings(UserOwnedMixin, Base):
    """Per-user import filters. A missing row means the defaults below."""

    __tablename__ = "import_settings"
    __table_args__ = (UniqueConstraint("user_id"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    speeds: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    rated: Mapped[bool]
    casual: Mapped[bool]
    initial_days: Mapped[int]
    initial_max_games: Mapped[int]


class SyncState(UserOwnedMixin, Base):
    """Incremental-sync watermark per (user, source)."""

    __tablename__ = "sync_state"
    __table_args__ = (UniqueConstraint("user_id", "source"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    username: Mapped[str] = mapped_column(String(64))
    # Start time of the newest game seen; the next sync fetches only games after it.
    last_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
