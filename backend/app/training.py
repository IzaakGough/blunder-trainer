"""Trainer: which puzzle to show next, and recording attempts.

Selection is deliberately one function (`select_next_puzzle`) so the spaced-repetition
daily session (#8) can replace it without touching the API or UI.
"""

from __future__ import annotations

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.models import Game, PlyAnalysis, Puzzle, PuzzleAttempt


def select_next_puzzle(
    session: Session, user_id: int, exclude_id: int | None = None
) -> Puzzle | None:
    """Unattempted puzzles first (newest game first), then a random attempted one.

    `exclude_id` (the puzzle just shown) is skipped unless it is the only puzzle.
    """
    attempted = exists().where(PuzzleAttempt.puzzle_id == Puzzle.id)
    base = select(Puzzle).where(Puzzle.user_id == user_id)
    if exclude_id is not None:
        base = base.where(Puzzle.id != exclude_id)

    fresh = session.scalars(
        base.join(Game, Game.id == Puzzle.game_id)
        .where(~attempted)
        .order_by(Game.played_at.desc(), Game.id.desc(), Puzzle.ply)
        .limit(1)
    ).first()
    if fresh is not None:
        return fresh
    puzzle = session.scalars(base.order_by(func.random()).limit(1)).first()
    if puzzle is None and exclude_id is not None:
        puzzle = session.scalars(
            select(Puzzle).where(Puzzle.user_id == user_id, Puzzle.id == exclude_id)
        ).first()
    return puzzle


def position_before_prev_move(session: Session, puzzle: Puzzle) -> str | None:
    """FEN before the opponent's last move (so the UI can animate it in).

    Derived from the stored analysis of the previous ply rather than stored on the puzzle;
    None if there is no previous ply (or its analysis is missing).
    """
    if puzzle.ply <= 1:
        return None
    return session.scalar(
        select(PlyAnalysis.fen_before).where(
            PlyAnalysis.game_id == puzzle.game_id, PlyAnalysis.ply == puzzle.ply - 1
        )
    )


def record_attempt(
    session: Session, puzzle: Puzzle, result: str, time_taken_ms: int
) -> PuzzleAttempt:
    """Store one attempt. Does not commit."""
    attempt = PuzzleAttempt(
        user_id=puzzle.user_id, puzzle_id=puzzle.id, result=result, time_taken_ms=time_taken_ms
    )
    session.add(attempt)
    session.flush()
    return attempt
