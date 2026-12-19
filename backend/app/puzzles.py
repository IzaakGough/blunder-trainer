"""Persistence for the puzzle detector (the detector itself is pure: app/detector.py).

Dedup: detector candidates are grouped into puzzles by `app.dedup.dedup_key` (normalised
position + best move), one puzzle per key per user, each with one `PuzzleOccurrence` per
(game, ply) where the mistake was made. See `detect_for_game`.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.dedup import dedup_key
from app.detector import DEFAULT_CONFIG, DetectorConfig, PuzzleCandidate, detect_from_rows
from app.models import Game, PlyAnalysis, Puzzle, PuzzleAttempt, PuzzleOccurrence
from app.srs import lapse
from app.training import update_srs

# Candidate fields that describe one occurrence (the rest describe the puzzle).
OCCURRENCE_FIELDS = (
    "played_move_uci",
    "played_move_san",
    "win_before",
    "win_after_played",
    "win_after_best",
)


def _candidates(session: Session, game: Game, config: DetectorConfig) -> list[PuzzleCandidate]:
    rows = session.scalars(select(PlyAnalysis).where(PlyAnalysis.game_id == game.id)).all()
    return detect_from_rows(rows, game.my_color, config) if rows else []


def detect_for_game(
    session: Session,
    game_id: int,
    config: DetectorConfig = DEFAULT_CONFIG,
    now: datetime | None = None,
) -> int:
    """Run the detector over a game's stored analysis and store the result. Does not commit.

    Idempotent. Each candidate becomes an occurrence of the puzzle with its dedup key
    (created if new). Occurrences of this game the detector no longer produces (or whose
    key changed) are removed, and a puzzle left without occurrences is deleted; ids of kept
    puzzles are stable, so their attempts and SRS state survive.

    Repeat mistakes: an occurrence at a (game, ply) not seen before, in a game played after
    my first attempt at the puzzle, is a lapse: the puzzle becomes due `now` with one more
    lapse (`caused_lapse` records the event for `app.srs.replay`) and goes to the top of
    the review queue (app.training). Re-runs never re-trigger it, and backfilled older
    games don't count. Returns the number of candidates found in this game.
    """
    now = now or datetime.now(UTC)
    game = session.get(Game, game_id)
    if game is None:
        raise ValueError(f"game {game_id} not found")
    candidates = {c.ply: c for c in _candidates(session, game, config)}
    keys = {ply: dedup_key(c.fen, c.best_move_uci) for ply, c in candidates.items()}

    existing = session.execute(
        select(PuzzleOccurrence, Puzzle.dedup_key)
        .join(Puzzle, Puzzle.id == PuzzleOccurrence.puzzle_id)
        .where(PuzzleOccurrence.game_id == game_id)
    ).all()
    touched: set[int] = set()
    kept: dict[int, PuzzleOccurrence] = {}
    for occ, key in existing:
        touched.add(occ.puzzle_id)
        if keys.get(occ.ply) == key:
            kept[occ.ply] = occ
        else:
            session.delete(occ)
    session.flush()
    seen_plies = {occ.ply for occ, _ in existing}

    for ply, c in candidates.items():
        occ_values = {f: getattr(c, f) for f in OCCURRENCE_FIELDS}
        if ply in kept:
            for field, value in occ_values.items():
                setattr(kept[ply], field, value)
            continue
        puzzle = session.scalar(
            select(Puzzle).where(Puzzle.user_id == game.user_id, Puzzle.dedup_key == keys[ply])
        )
        if puzzle is None:
            puzzle = Puzzle(user_id=game.user_id, game_id=game_id, dedup_key=keys[ply], **asdict(c))
            session.add(puzzle)
            session.flush()
        occ = PuzzleOccurrence(
            user_id=game.user_id,
            puzzle_id=puzzle.id,
            game_id=game_id,
            ply=ply,
            created_at=now,
            **occ_values,
        )
        if ply not in seen_plies and _is_repeat(session, puzzle.id, game):
            occ.caused_lapse = True
            update_srs(session, puzzle, lambda prev: lapse(prev, now))
        session.add(occ)
        touched.add(puzzle.id)
    session.flush()

    for puzzle_id in touched:
        _refresh_canonical(session, puzzle_id, game_id, candidates, config)
    session.flush()
    return len(candidates)


def _is_repeat(session: Session, puzzle_id: int, game: Game) -> bool:
    """Was `game` played after my first daily-session attempt at the puzzle? (Free
    practice doesn't schedule a puzzle, so it can't make a repeat mistake a lapse.)"""
    first = session.scalar(
        select(func.min(PuzzleAttempt.created_at)).where(
            PuzzleAttempt.puzzle_id == puzzle_id, PuzzleAttempt.mode == "session"
        )
    )
    return first is not None and game.played_at > first


def _refresh_canonical(
    session: Session,
    puzzle_id: int,
    game_id: int,
    candidates: dict[int, PuzzleCandidate],
    config: DetectorConfig,
) -> None:
    """Delete the puzzle if it has no occurrences, else copy its canonical occurrence's
    detector output (the most recently played game's) onto it."""
    puzzle = session.get_one(Puzzle, puzzle_id)
    canonical = session.execute(
        select(PuzzleOccurrence.game_id, PuzzleOccurrence.ply)
        .join(Game, Game.id == PuzzleOccurrence.game_id)
        .where(PuzzleOccurrence.puzzle_id == puzzle_id)
        .order_by(Game.played_at.desc(), Game.id.desc(), PuzzleOccurrence.ply.desc())
        .limit(1)
    ).first()
    if canonical is None:
        session.delete(puzzle)
        return
    c_game, c_ply = canonical
    if c_game == game_id:
        values = asdict(candidates[c_ply])
    elif (puzzle.game_id, puzzle.ply) != (c_game, c_ply):
        # The canonical occurrence moved to another game: re-derive its detector output.
        other = session.get_one(Game, c_game)
        found = {c.ply: c for c in _candidates(session, other, config)}
        if c_ply not in found:
            return  # that game's puzzles are stale; its own re-run will fix them
        values = asdict(found[c_ply])
    else:
        return
    puzzle.game_id = c_game
    _set_fields(puzzle, values)


def _set_fields(puzzle: Puzzle, values: dict[str, Any]) -> None:
    changed = False
    for field, value in values.items():
        if getattr(puzzle, field) != value:
            setattr(puzzle, field, value)
            changed = True
    if changed:
        puzzle.updated_at = func.now()


def analysed_game_ids(session: Session, user_id: int | None = None) -> list[int]:
    """Games that have stored analysis, oldest first."""
    stmt = select(PlyAnalysis.game_id).distinct()
    if user_id is not None:
        stmt = stmt.where(PlyAnalysis.user_id == user_id)
    return sorted(session.scalars(stmt).all())
