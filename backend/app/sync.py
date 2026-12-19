"""Incremental game sync: importer -> games table, deduped on (user, source, external_id).

Source-agnostic: it only sees `GameImporter` / `ImportedGame`. Reused by auto-sync and
backfill (#13) via `sync_source(..., since=..., until=...)`.
"""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.importers import GameImporter, ImportFilters
from app.jobs import enqueue_analysis
from app.models import Game, ImportSettings, SyncState, User

DEFAULT_SPEEDS = ["blitz", "rapid", "classical"]
DEFAULT_INITIAL_DAYS = 90
DEFAULT_INITIAL_MAX_GAMES = 200


class SyncConfigError(Exception):
    """Sync can't run as configured (e.g. no username set)."""


@dataclass
class SyncResult:
    source: str
    fetched: int = 0
    imported: int = 0
    new_game_ids: list[int] = field(default_factory=list)


def get_import_settings(session: Session, user_id: int) -> ImportSettings:
    """The user's import settings row, or an unsaved one holding the defaults."""
    row = session.scalar(select(ImportSettings).where(ImportSettings.user_id == user_id))
    return row or ImportSettings(
        user_id=user_id,
        speeds=list(DEFAULT_SPEEDS),
        rated=True,
        casual=True,
        initial_days=DEFAULT_INITIAL_DAYS,
        initial_max_games=DEFAULT_INITIAL_MAX_GAMES,
    )


def filters_from(settings: ImportSettings) -> ImportFilters:
    return ImportFilters(
        speeds=frozenset(settings.speeds),  # type: ignore[arg-type]
        rated=settings.rated,
        casual=settings.casual,
    )


def store_games(session: Session, user_id: int, games: list) -> list[int]:
    """Insert games, skipping ones already imported. Returns ids of new rows."""
    if not games:
        return []
    rows = []
    for g in games:
        row = asdict(g)
        row["user_id"] = user_id
        rows.append(row)
    stmt = (
        insert(Game)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["user_id", "source", "external_id"])
        .returning(Game.id)
    )
    return list(session.scalars(stmt))


def sync_source(
    session: Session,
    importer: GameImporter,
    username: str,
    *,
    user_id: int,
    settings: ImportSettings,
    now: datetime | None = None,
) -> SyncResult:
    """Fetch games newer than the watermark (first sync: the initial window) and store them.

    All-or-nothing: if the importer fails mid-stream nothing is written, so the watermark
    never skips games. New games get an analysis job queued. Commits on success.
    """
    now = now or datetime.now(UTC)
    source = importer.source
    state = session.scalar(
        select(SyncState).where(SyncState.user_id == user_id, SyncState.source == source)
    )
    if state is None:
        state = SyncState(user_id=user_id, source=source, username=username)
        session.add(state)
    elif state.username.lower() != username.lower():
        # A different account: start over with the initial window.
        state.username = username
        state.last_played_at = None

    if state.last_played_at is not None:
        since = state.last_played_at + timedelta(milliseconds=1)
        max_games = None
    else:
        since = now - timedelta(days=settings.initial_days)
        max_games = settings.initial_max_games

    games = list(
        importer.fetch_games(
            username, filters=filters_from(settings), since=since, max_games=max_games
        )
    )
    new_ids = store_games(session, user_id, games)
    # Same transaction: a game is never stored without its analysis job.
    enqueue_analysis(session, user_id, new_ids)

    if games:
        newest = max(g.played_at for g in games)
        if state.last_played_at is None or newest > state.last_played_at:
            state.last_played_at = newest
    state.last_synced_at = now
    session.commit()
    return SyncResult(
        source=source, fetched=len(games), imported=len(new_ids), new_game_ids=new_ids
    )


def source_usernames(user: User) -> dict[str, str]:
    """Configured account per source. Chess.com will add its username here."""
    return {"lichess": user.lichess_username} if user.lichess_username else {}


def sync_user(
    session: Session,
    user_id: int,
    importers: dict[str, GameImporter],
    now: datetime | None = None,
) -> list[SyncResult]:
    user = session.get(User, user_id)
    if user is None:
        raise SyncConfigError("Unknown user")
    usernames = source_usernames(user)
    if not usernames:
        raise SyncConfigError("Set your Lichess username in settings first")
    settings = get_import_settings(session, user_id)
    return [
        sync_source(
            session, importers[source], username, user_id=user_id, settings=settings, now=now
        )
        for source, username in usernames.items()
    ]
