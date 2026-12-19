from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.detector import DETECTOR_VERSION
from app.models import DEFAULT_USER_ID, Game, Puzzle, PuzzleOccurrence
from app.srs import Grade, interval_days
from app.training import (
    Selection,
    SessionProgress,
    daily_session,
    position_before_prev_move,
    practice_puzzle,
    record_attempt,
)

router = APIRouter(prefix="/api", tags=["puzzles"])

PuzzleTypeName = Literal["blunder", "missed_opportunity"]


class LineStep(BaseModel):
    uci: str
    san: str
    # My plies only: other moves that also clearly win here ("good, but there's a better one").
    alternatives: list[str] = []


class Occurrence(BaseModel):
    """One game where I made this puzzle's mistake."""

    game_id: int
    ply: int
    played_move_uci: str
    played_move_san: str
    win_before: float
    win_after_played: float
    win_after_best: float
    caused_lapse: bool  # found after I had already trained the puzzle (a repeat mistake)
    created_at: datetime
    lichess_url: str  # the game at this ply
    played_at: datetime
    opponent_name: str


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
    # Verified solution (app/lines.py): my move first, alternating with the opponent's
    # replies, ending on my move. None until generated: the solution is `best_move_uci`.
    line: list[LineStep] | None
    line_version: int | None
    created_at: datetime
    reported_at: datetime | None  # set = reported as a bad puzzle; hidden from training
    report_reason: str | None
    # From the game:
    game_url: str
    lichess_url: str  # the game at this ply
    played_at: datetime
    opponent_name: str
    time_control: str
    # Every game where I made this mistake, most recent first. The puzzle's own game, ply
    # and played move are the first (most recent) one's. miss_count = len(occurrences).
    miss_count: int
    occurrences: list[Occurrence]


class PuzzlesPage(BaseModel):
    total: int
    detector_version: int  # current detector version
    items: list[PuzzleSummary]


@router.get("/puzzles", response_model=PuzzlesPage, name="listPuzzles")
def list_puzzles(
    session: Annotated[Session, Depends(get_db)],
    type: Annotated[PuzzleTypeName | None, Query()] = None,
    reported: Annotated[
        bool | None, Query(description="true: reported only; false: unreported only")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PuzzlesPage:
    """Detected puzzles, newest game first (the hidden review page)."""
    where = [Puzzle.user_id == DEFAULT_USER_ID]
    if type is not None:
        where.append(Puzzle.type == type)
    if reported is not None:
        where.append(Puzzle.reported_at.is_not(None) if reported else Puzzle.reported_at.is_(None))
    total = session.scalar(select(func.count()).select_from(Puzzle).where(*where)) or 0
    rows = session.execute(
        select(Puzzle, Game)
        .join(Game, Game.id == Puzzle.game_id)
        .where(*where)
        .order_by(Game.played_at.desc(), Game.id.desc(), Puzzle.ply)
        .limit(limit)
        .offset(offset)
    ).all()
    occurrences = _occurrences(session, [p.id for p, _ in rows])
    items = [_summary(p, g, occurrences.get(p.id, [])) for p, g in rows]
    return PuzzlesPage(total=total, detector_version=DETECTOR_VERSION, items=items)


def _occurrences(session: Session, puzzle_ids: list[int]) -> dict[int, list[Occurrence]]:
    rows = session.execute(
        select(PuzzleOccurrence, Game)
        .join(Game, Game.id == PuzzleOccurrence.game_id)
        .where(PuzzleOccurrence.puzzle_id.in_(puzzle_ids))
        .order_by(Game.played_at.desc(), Game.id.desc(), PuzzleOccurrence.ply.desc())
    ).all()
    out: dict[int, list[Occurrence]] = {}
    for o, g in rows:
        out.setdefault(o.puzzle_id, []).append(
            Occurrence(
                game_id=o.game_id,
                ply=o.ply,
                played_move_uci=o.played_move_uci,
                played_move_san=o.played_move_san,
                win_before=o.win_before,
                win_after_played=o.win_after_played,
                win_after_best=o.win_after_best,
                caused_lapse=o.caused_lapse,
                created_at=o.created_at,
                lichess_url=f"{g.url}#{o.ply}",
                played_at=g.played_at,
                opponent_name=g.opponent_name,
            )
        )
    return out


def _summary(p: Puzzle, g: Game, occurrences: list[Occurrence]) -> PuzzleSummary:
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
        line=[LineStep(**s) for s in p.line] if p.line else None,
        line_version=p.line_version,
        created_at=p.created_at,
        reported_at=p.reported_at,
        report_reason=p.report_reason,
        game_url=g.url,
        lichess_url=f"{g.url}#{p.ply}",
        played_at=g.played_at,
        opponent_name=g.opponent_name,
        time_control=g.time_control,
        miss_count=len(occurrences),
        occurrences=occurrences,
    )


class TrainingPuzzle(PuzzleSummary):
    # Position before the opponent's last move (`prev_move_uci`), to animate it in.
    prev_fen: str | None


class Progress(BaseModel):
    reviews_done: int
    reviews_total: int
    new_done: int
    new_total: int
    new_per_day: int
    due_tomorrow: int  # reviews due by the end of tomorrow
    puzzles_total: int  # trainable puzzles (not reported, not learned)
    learned: int  # retired: interval past the training setting `retire_after_days`


class NextPuzzle(BaseModel):
    # None when today's session is done (or there are no puzzles yet).
    puzzle: TrainingPuzzle | None
    kind: Literal["review", "new", "practice"] | None
    progress: Progress


@router.get("/train/next", response_model=NextPuzzle, name="getNextPuzzle", tags=["train"])
def get_next_puzzle(
    session: Annotated[Session, Depends(get_db)],
    exclude: Annotated[
        int | None, Query(description="Puzzle just shown; skipped if possible")
    ] = None,
) -> NextPuzzle:
    """Next puzzle of today's session: due reviews, then capped new ones (app/training.py)."""
    return _next(session, daily_session(session, DEFAULT_USER_ID, datetime.now(UTC), exclude))


@router.get("/train/practice", response_model=NextPuzzle, name="getPracticePuzzle", tags=["train"])
def get_practice_puzzle(
    session: Annotated[Session, Depends(get_db)],
    exclude: Annotated[
        int | None, Query(description="Puzzle just shown; skipped if possible")
    ] = None,
) -> NextPuzzle:
    """A free-practice puzzle: any trainable (not reported, not learned) puzzle, weighted
    towards weak ones; never the one just shown unless it's the only one. Record its
    attempt with `mode: "practice"` so the schedule is left alone. Puzzle null = none."""
    return _next(session, practice_puzzle(session, DEFAULT_USER_ID, datetime.now(UTC), exclude))


def _next(session: Session, sel: Selection) -> NextPuzzle:
    progress = _progress(sel.progress)
    if sel.puzzle is None:
        return NextPuzzle(puzzle=None, kind=None, progress=progress)
    game = session.get_one(Game, sel.puzzle.game_id)
    return NextPuzzle(
        puzzle=TrainingPuzzle(
            **_summary(
                sel.puzzle, game, _occurrences(session, [sel.puzzle.id]).get(sel.puzzle.id, [])
            ).model_dump(),
            prev_fen=position_before_prev_move(session, sel.puzzle),
        ),
        kind=sel.kind,
        progress=progress,
    )


def _progress(p: SessionProgress) -> Progress:
    return Progress(
        reviews_done=p.reviews_done,
        reviews_total=p.reviews_total,
        new_done=p.new_done,
        new_total=p.new_total,
        new_per_day=p.new_per_day,
        due_tomorrow=p.due_tomorrow,
        puzzles_total=p.puzzles_total,
        learned=p.learned,
    )


AttemptResult = Literal["correct", "failed", "revealed"]
GradeName = Literal["again", "hard", "good", "easy"]


class AttemptIn(BaseModel):
    result: AttemptResult
    time_taken_ms: int = Field(ge=0)
    # Solved, but only after an "also good" (non-best but winning) move had to be retried.
    had_alternative: bool = False
    # 'practice' (free practice): stored for stats; the schedule is not changed.
    mode: Literal["session", "practice"] = "session"


class Attempt(BaseModel):
    id: int
    puzzle_id: int
    result: AttemptResult
    time_taken_ms: int
    grade: GradeName  # automatic FSRS grade
    had_alternative: bool
    mode: Literal["session", "practice"]
    created_at: datetime
    # When the puzzle comes back in the daily session (unchanged by practice attempts;
    # None = practised but never scheduled, i.e. still new).
    next_due: datetime | None
    interval_days: float | None


@router.post(
    "/puzzles/{puzzle_id}/attempts",
    response_model=Attempt,
    status_code=201,
    name="recordAttempt",
)
def post_attempt(
    puzzle_id: int, body: AttemptIn, session: Annotated[Session, Depends(get_db)]
) -> Attempt:
    """Record one solve attempt ('revealed' = pressed "Show solution", a fail), grade it
    automatically and reschedule the puzzle (FSRS); practice attempts don't reschedule."""
    puzzle = _my_puzzle(session, puzzle_id)
    attempt, srs = record_attempt(
        session,
        puzzle,
        body.result,
        body.time_taken_ms,
        had_alternative=body.had_alternative,
        mode=body.mode,
    )
    session.commit()
    return Attempt(
        id=attempt.id,
        puzzle_id=attempt.puzzle_id,
        result=attempt.result,
        time_taken_ms=attempt.time_taken_ms,
        grade=Grade(attempt.grade).name.lower(),
        had_alternative=attempt.had_alternative,
        mode=body.mode,
        created_at=attempt.created_at,
        next_due=srs.due if srs else None,
        interval_days=round(interval_days(srs), 2) if srs else None,
    )


class ReportIn(BaseModel):
    # Optional short reason, e.g. "wrong solution", "not a real tactic", "ambiguous".
    reason: str | None = Field(default=None, max_length=500)


class PuzzleReport(BaseModel):
    puzzle_id: int
    reported_at: datetime | None  # None = not reported (restored)
    report_reason: str | None


def _my_puzzle(session: Session, puzzle_id: int) -> Puzzle:
    puzzle = session.get(Puzzle, puzzle_id)
    if puzzle is None or puzzle.user_id != DEFAULT_USER_ID:
        raise HTTPException(status_code=404, detail="Puzzle not found")
    return puzzle


def _report(p: Puzzle) -> PuzzleReport:
    return PuzzleReport(puzzle_id=p.id, reported_at=p.reported_at, report_reason=p.report_reason)


@router.put("/puzzles/{puzzle_id}/report", response_model=PuzzleReport, name="reportPuzzle")
def report_puzzle(
    puzzle_id: int, body: ReportIn, session: Annotated[Session, Depends(get_db)]
) -> PuzzleReport:
    """Report a bad puzzle: hides it from all training queues until restored. Records no
    attempt and leaves its SRS state alone. Idempotent: reporting again keeps the original
    `reported_at` and replaces the reason (if one is given)."""
    puzzle = _my_puzzle(session, puzzle_id)
    if puzzle.reported_at is None:
        puzzle.reported_at = datetime.now(UTC)
    reason = (body.reason or "").strip()
    if reason:
        puzzle.report_reason = reason
    session.commit()
    return _report(puzzle)


@router.delete("/puzzles/{puzzle_id}/report", response_model=PuzzleReport, name="restorePuzzle")
def restore_puzzle(puzzle_id: int, session: Annotated[Session, Depends(get_db)]) -> PuzzleReport:
    """Clear a report: the puzzle returns to the queues with its SRS state intact.
    Idempotent."""
    puzzle = _my_puzzle(session, puzzle_id)
    puzzle.reported_at = None
    puzzle.report_reason = None
    session.commit()
    return _report(puzzle)
