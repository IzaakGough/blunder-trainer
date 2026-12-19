"""Incremental game sync: importer -> games table, deduped on (user, source, external_id).

Source-agnostic: it only sees `GameImporter` / `ImportedGame`. `sync_source` fetches newer
games (incremental / auto-sync); `backfill_source` fetches older ones. Both go through
`_import_window` (fetch -> dedup insert -> queue analysis) and hold a per-(user, source)
Postgres advisory lock, so concurrent calls (two tabs, button during auto-sync) never overlap:
the second caller gets `SyncInProgressError`.
"""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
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


class SyncInProgressError(Exception):
    """Another sync/backfill for the same user and source is already running."""


@dataclass
class SyncResult:
    source: str
    fetched: int = 0
    imported: int = 0
    new_game_ids: list[int] = field(default_factory=list)


@dataclass
class BackfillResult(SyncResult):
    # True if the batch was full, so older games probably remain.
    more_remaining: bool = False
    until: datetime | None = None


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


def acquire_sync_lock(session: Session, user_id: int, source: str) -> None:
    """Take the (user, source) sync lock for the current transaction (released on commit or
    rollback). Raises `SyncInProgressError` if another session holds it."""
    got = session.scalar(
        text("SELECT pg_try_advisory_xact_lock(:user_id, hashtext(:key))"),
        {"user_id": user_id, "key": f"sync:{source}"},
    )
    if not got:
        raise SyncInProgressError(f"A {source} sync is already running")


def _import_window(
    session: Session,
    importer: GameImporter,
    username: str,
    *,
    user_id: int,
    settings: ImportSettings,
    since: datetime | None,
    until: datetime | None,
    max_games: int | None,
) -> tuple[list, list[int]]:
    """Fetch games in [since, until] through the import filters, insert the new ones and
    queue their analysis in the same transaction (a game is never stored without its job).
    Does not commit. Returns (fetched games, new game ids)."""
    games = list(
        importer.fetch_games(
            username, filters=filters_from(settings), since=since, until=until, max_games=max_games
        )
    )
    new_ids = store_games(session, user_id, games)
    enqueue_analysis(session, user_id, new_ids)
    return games, new_ids


def _get_state(session: Session, user_id: int, source: str) -> SyncState | None:
    return session.scalar(
        select(SyncState).where(SyncState.user_id == user_id, SyncState.source == source)
    )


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
    never skips games. New games get an analysis job queued. Commits on success. Raises
    `SyncInProgressError` if a sync/backfill for this user and source is already running.
    """
    now = now or datetime.now(UTC)
    source = importer.source
    acquire_sync_lock(session, user_id, source)
    state = _get_state(session, user_id, source)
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

    games, new_ids = _import_window(
        session,
        importer,
        username,
        user_id=user_id,
        settings=settings,
        since=since,
        until=None,
        max_games=max_games,
    )
    if games:
        newest = max(g.played_at for g in games)
        if state.last_played_at is None or newest > state.last_played_at:
            state.last_played_at = newest
    state.last_synced_at = now
    session.commit()
    return SyncResult(
        source=source, fetched=len(games), imported=len(new_ids), new_game_ids=new_ids
    )


def backfill_source(
    session: Session,
    importer: GameImporter,
    username: str,
    *,
    user_id: int,
    settings: ImportSettings,
    batch_size: int,
    now: datetime | None = None,
) -> BackfillResult:
    """Import up to `batch_size` games older than the oldest stored game of this account
    (none stored: older than the initial-sync window). Filters apply as for sync; new games
    get analysis queued. Leaves the incremental-sync watermark alone. Commits on success.
    """
    now = now or datetime.now(UTC)
    source = importer.source
    acquire_sync_lock(session, user_id, source)
    oldest = session.scalar(
        select(func.min(Game.played_at)).where(
            Game.user_id == user_id,
            Game.source == source,
            func.lower(Game.my_name) == username.lower(),
        )
    )
    until = (
        oldest - timedelta(milliseconds=1)
        if oldest is not None
        else now - timedelta(days=settings.initial_days)
    )
    games, new_ids = _import_window(
        session,
        importer,
        username,
        user_id=user_id,
        settings=settings,
        since=None,
        until=until,
        max_games=batch_size,
    )
    session.commit()
    return BackfillResult(
        source=source,
        fetched=len(games),
        imported=len(new_ids),
        new_game_ids=new_ids,
        more_remaining=len(games) >= batch_size,
        until=until,
    )


def is_stale(last_synced_at: datetime | None, now: datetime, threshold: timedelta) -> bool:
    """Whether auto-sync should run: never synced, or last synced longer ago than threshold."""
    return last_synced_at is None or now - last_synced_at >= threshold


def last_synced_at(session: Session, user_id: int, sources: list[str]) -> datetime | None:
    """The least recent sync over `sources` (None if any was never synced)."""
    times = []
    for source in sources:
        state = _get_state(session, user_id, source)
        if state is None or state.last_synced_at is None:
            return None
        times.append(state.last_synced_at)
    return min(times) if times else None


def source_usernames(user: User) -> dict[str, str]:
    """Configured account per source. Chess.com will add its username here."""
    return {"lichess": user.lichess_username} if user.lichess_username else {}


def configured_usernames(session: Session, user_id: int) -> dict[str, str]:
    user = session.get(User, user_id)
    if user is None:
        raise SyncConfigError("Unknown user")
    usernames = source_usernames(user)
    if not usernames:
        raise SyncConfigError("Set your Lichess username in settings first")
    return usernames


def sync_user(
    session: Session,
    user_id: int,
    importers: dict[str, GameImporter],
    now: datetime | None = None,
) -> list[SyncResult]:
    usernames = configured_usernames(session, user_id)
    settings = get_import_settings(session, user_id)
    return [
        sync_source(
            session, importers[source], username, user_id=user_id, settings=settings, now=now
        )
        for source, username in usernames.items()
    ]


def backfill_user(
    session: Session,
    user_id: int,
    importers: dict[str, GameImporter],
    *,
    batch_size: int,
    now: datetime | None = None,
) -> list[BackfillResult]:
    usernames = configured_usernames(session, user_id)
    settings = get_import_settings(session, user_id)
    return [
        backfill_source(
            session,
            importers[source],
            username,
            user_id=user_id,
            settings=settings,
            batch_size=batch_size,
            now=now,
        )
        for source, username in usernames.items()
    ]
