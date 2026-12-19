from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import jobs
from app.db import get_db
from app.models import DEFAULT_USER_ID, Game

router = APIRouter(prefix="/api/analysis", tags=["analysis"])


class AnalysisProgress(BaseModel):
    total_games: int
    analysed: int
    pending: int
    running: int
    failed: int


def read_progress(session: Session, user_id: int) -> AnalysisProgress:
    p = jobs.progress(session, user_id)
    total = session.scalar(select(func.count()).where(Game.user_id == user_id)) or 0
    return AnalysisProgress(
        total_games=total, analysed=p.done, pending=p.pending, running=p.running, failed=p.failed
    )


@router.get("/progress", response_model=AnalysisProgress, name="getAnalysisProgress")
def get_progress(session: Annotated[Session, Depends(get_db)]) -> AnalysisProgress:
    return read_progress(session, DEFAULT_USER_ID)


@router.post("/retry", response_model=AnalysisProgress, name="retryFailedAnalysis")
def retry_failed(session: Annotated[Session, Depends(get_db)]) -> AnalysisProgress:
    """Re-queue every failed analysis job."""
    jobs.retry_failed(session, DEFAULT_USER_ID)
    return read_progress(session, DEFAULT_USER_ID)
