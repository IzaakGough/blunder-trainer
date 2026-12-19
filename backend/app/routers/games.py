from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.importers import GameImporter, ImporterError, get_importers
from app.models import DEFAULT_USER_ID, AnalysisJob, Game
from app.sync import (
    SyncConfigError,
    SyncInProgressError,
    backfill_user,
    configured_usernames,
    is_stale,
    last_synced_at,
    sync_user,
)

router = APIRouter(prefix="/api", tags=["games"])


class GameSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    external_id: str
    url: str
    played_at: datetime
    speed: str
    rated: bool
    time_control: str
    my_color: str
    opponent_name: str
    my_rating: int | None
    opponent_rating: int | None
    result: str
    outcome: str
    # None: no analysis job (shouldn't happen for games imported after #3).
    analysis_status: Literal["pending", "running", "done", "failed"] | None = None


class GamesPage(BaseModel):
    total: int
    items: list[GameSummary]


class SourceSyncResult(BaseModel):
    source: str
    fetched: int
    imported: int


class SyncResponse(BaseModel):
    results: list[SourceSyncResult]
    total_games: int


class SourceBackfillResult(SourceSyncResult):
    more_remaining: bool
    """True if the batch was full, so older games probably remain."""


class BackfillResponse(BaseModel):
    results: list[SourceBackfillResult]
    total_games: int


class SyncStatus(BaseModel):
    configured: bool
    last_synced_at: datetime | None
    """Least recent sync over the configured sources (None: never synced)."""
    stale: bool
    """True if auto-sync should run now (configured and last sync older than the threshold)."""
    stale_after_seconds: float


_SYNC_ERRORS = {
    400: {"description": "Not configured"},
    409: {"description": "A sync or backfill is already running"},
    502: {"description": "Source failed"},
}


def _count(session: Session, user_id: int) -> int:
    return session.scalar(select(func.count()).where(Game.user_id == user_id)) or 0


@router.get("/games", response_model=GamesPage, name="listGames")
def list_games(
    session: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> GamesPage:
    user_id = DEFAULT_USER_ID
    rows = session.execute(
        select(Game, AnalysisJob.status)
        .outerjoin(AnalysisJob, AnalysisJob.game_id == Game.id)
        .where(Game.user_id == user_id)
        .order_by(Game.played_at.desc(), Game.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = []
    for game, status in rows:
        item = GameSummary.model_validate(game)
        item.analysis_status = status
        items.append(item)
    return GamesPage(total=_count(session, user_id), items=items)


@router.post(
    "/sync",
    response_model=SyncResponse,
    name="syncGames",
    responses=_SYNC_ERRORS,
)
def sync_games(
    session: Annotated[Session, Depends(get_db)],
    importers: Annotated[dict[str, GameImporter], Depends(get_importers)],
) -> SyncResponse:
    """Import games newer than the last sync (first sync: the initial window)."""
    user_id = DEFAULT_USER_ID
    try:
        results = sync_user(session, user_id, importers)
    except Exception as exc:
        _raise_sync_error(session, exc)
    return SyncResponse(
        results=[
            SourceSyncResult(source=r.source, fetched=r.fetched, imported=r.imported)
            for r in results
        ],
        total_games=_count(session, user_id),
    )


def _raise_sync_error(session: Session, exc: Exception) -> NoReturn:
    session.rollback()
    if isinstance(exc, SyncConfigError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, SyncInProgressError):
        raise HTTPException(status_code=409, detail="A sync is already running") from exc
    if isinstance(exc, ImporterError):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    raise exc


@router.get("/sync/status", response_model=SyncStatus, name="getSyncStatus")
def sync_status(session: Annotated[Session, Depends(get_db)]) -> SyncStatus:
    """Whether the frontend should auto-sync on open (staleness is judged by server time)."""
    user_id = DEFAULT_USER_ID
    threshold = timedelta(minutes=get_settings().auto_sync_stale_minutes)
    try:
        sources = list(configured_usernames(session, user_id))
    except SyncConfigError:
        sources = []
    last = last_synced_at(session, user_id, sources) if sources else None
    return SyncStatus(
        configured=bool(sources),
        last_synced_at=last,
        stale=bool(sources) and is_stale(last, datetime.now(UTC), threshold),
        stale_after_seconds=threshold.total_seconds(),
    )


@router.post(
    "/sync/backfill",
    response_model=BackfillResponse,
    name="backfillGames",
    responses=_SYNC_ERRORS,
)
def backfill_games(
    session: Annotated[Session, Depends(get_db)],
    importers: Annotated[dict[str, GameImporter], Depends(get_importers)],
    batch_size: Annotated[int | None, Query(ge=1, le=5000)] = None,
) -> BackfillResponse:
    """Import a batch of games older than the oldest stored one, and queue their analysis."""
    user_id = DEFAULT_USER_ID
    size = batch_size or get_settings().backfill_batch_size
    try:
        results = backfill_user(session, user_id, importers, batch_size=size)
    except Exception as exc:
        _raise_sync_error(session, exc)
    return BackfillResponse(
        results=[
            SourceBackfillResult(
                source=r.source,
                fetched=r.fetched,
                imported=r.imported,
                more_remaining=r.more_remaining,
            )
            for r in results
        ],
        total_games=_count(session, user_id),
    )
