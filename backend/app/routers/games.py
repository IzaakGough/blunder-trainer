from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.importers import GameImporter, ImporterError, get_importers
from app.models import DEFAULT_USER_ID, AnalysisJob, Game
from app.sync import SyncConfigError, sync_user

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
    responses={400: {"description": "Not configured"}, 502: {"description": "Source failed"}},
)
def sync_games(
    session: Annotated[Session, Depends(get_db)],
    importers: Annotated[dict[str, GameImporter], Depends(get_importers)],
) -> SyncResponse:
    user_id = DEFAULT_USER_ID
    try:
        results = sync_user(session, user_id, importers)
    except SyncConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ImporterError as exc:
        session.rollback()
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return SyncResponse(
        results=[
            SourceSyncResult(source=r.source, fetched=r.fetched, imported=r.imported)
            for r in results
        ],
        total_games=_count(session, user_id),
    )
