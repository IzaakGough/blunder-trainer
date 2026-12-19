from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.detector import DETECTOR_VERSION
from app.models import DEFAULT_USER_ID, Game, Puzzle
from app.training import position_before_prev_move, record_attempt, select_next_puzzle

router = APIRouter(prefix="/api", tags=["puzzles"])

PuzzleTypeName = Literal["blunder", "missed_opportunity"]


class PuzzleSummary(BaseModel):
    id: int
    game_id: int
    ply: int
    type: PuzzleTypeName
    fen: str
    my_color: Literal["white", "black"]
    best_move_uci: str
    best_move_san: str
    best_line: list[str]
    played_move_uci: str
    played_move_san: str
    win_before: float
    win_after_played: float
    win_after_best: float
    prev_move_uci: str | None
    detector_version: int
    created_at: datetime
    # From the game:
    game_url: str
    lichess_url: str  # the game at this ply
    played_at: datetime
    opponent_name: str
    time_control: str


class PuzzlesPage(BaseModel):
    total: int
    detector_version: int  # current detector version
    items: list[PuzzleSummary]


@router.get("/puzzles", response_model=PuzzlesPage, name="listPuzzles")
def list_puzzles(
    session: Annotated[Session, Depends(get_db)],
    type: Annotated[PuzzleTypeName | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PuzzlesPage:
    """Detected puzzles, newest game first (the hidden review page)."""
    where = [Puzzle.user_id == DEFAULT_USER_ID]
    if type is not None:
        where.append(Puzzle.type == type)
    total = session.scalar(select(func.count()).select_from(Puzzle).where(*where)) or 0
    rows = session.execute(
        select(Puzzle, Game)
        .join(Game, Game.id == Puzzle.game_id)
        .where(*where)
        .order_by(Game.played_at.desc(), Game.id.desc(), Puzzle.ply)
        .limit(limit)
        .offset(offset)
    ).all()
    items = [_summary(p, g) for p, g in rows]
    return PuzzlesPage(total=total, detector_version=DETECTOR_VERSION, items=items)


def _summary(p: Puzzle, g: Game) -> PuzzleSummary:
    return PuzzleSummary(
        id=p.id,
        game_id=p.game_id,
        ply=p.ply,
        type=p.type,
        fen=p.fen,
        my_color=p.my_color,
        best_move_uci=p.best_move_uci,
        best_move_san=p.best_move_san,
        best_line=p.best_line,
        played_move_uci=p.played_move_uci,
        played_move_san=p.played_move_san,
        win_before=p.win_before,
        win_after_played=p.win_after_played,
        win_after_best=p.win_after_best,
        prev_move_uci=p.prev_move_uci,
        detector_version=p.detector_version,
        created_at=p.created_at,
        game_url=g.url,
        lichess_url=f"{g.url}#{p.ply}",
        played_at=g.played_at,
        opponent_name=g.opponent_name,
        time_control=g.time_control,
    )


class TrainingPuzzle(PuzzleSummary):
    # Position before the opponent's last move (`prev_move_uci`), to animate it in.
    prev_fen: str | None


class NextPuzzle(BaseModel):
    puzzle: TrainingPuzzle | None  # None when there are no puzzles yet


@router.get("/train/next", response_model=NextPuzzle, name="getNextPuzzle", tags=["train"])
def get_next_puzzle(
    session: Annotated[Session, Depends(get_db)],
    exclude: Annotated[
        int | None, Query(description="Puzzle just shown; skipped if possible")
    ] = None,
) -> NextPuzzle:
    """The next puzzle to train: unattempted first, then random (see app/training.py)."""
    puzzle = select_next_puzzle(session, DEFAULT_USER_ID, exclude)
    if puzzle is None:
        return NextPuzzle(puzzle=None)
    game = session.get_one(Game, puzzle.game_id)
    return NextPuzzle(
        puzzle=TrainingPuzzle(
            **_summary(puzzle, game).model_dump(),
            prev_fen=position_before_prev_move(session, puzzle),
        )
    )


AttemptResult = Literal["correct", "failed", "revealed"]


class AttemptIn(BaseModel):
    result: AttemptResult
    time_taken_ms: int = Field(ge=0)


class Attempt(BaseModel):
    id: int
    puzzle_id: int
    result: AttemptResult
    time_taken_ms: int
    created_at: datetime


@router.post(
    "/puzzles/{puzzle_id}/attempts",
    response_model=Attempt,
    status_code=201,
    name="recordAttempt",
)
def post_attempt(
    puzzle_id: int, body: AttemptIn, session: Annotated[Session, Depends(get_db)]
) -> Attempt:
    """Record one solve attempt ('revealed' = pressed "Show solution", a fail)."""
    puzzle = session.get(Puzzle, puzzle_id)
    if puzzle is None or puzzle.user_id != DEFAULT_USER_ID:
        raise HTTPException(status_code=404, detail="Puzzle not found")
    attempt = record_attempt(session, puzzle, body.result, body.time_taken_ms)
    session.commit()
    return Attempt(
        id=attempt.id,
        puzzle_id=attempt.puzzle_id,
        result=attempt.result,
        time_taken_ms=attempt.time_taken_ms,
        created_at=attempt.created_at,
    )
