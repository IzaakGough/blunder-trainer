"""Persistence for the puzzle detector (the detector itself is pure: app/detector.py)."""

from __future__ import annotations

from dataclasses import asdict

from sqlalchemy import and_, case, delete, func, null, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.detector import DEFAULT_CONFIG, DetectorConfig, detect_from_rows
from app.models import Game, PlyAnalysis, Puzzle


def detect_for_game(session: Session, game_id: int, config: DetectorConfig = DEFAULT_CONFIG) -> int:
    """Run the detector over a game's stored analysis and store the result. Does not commit.

    Idempotent: puzzles are upserted on (game_id, ply), so a puzzle's id survives re-runs
    (and so will anything that references it, e.g. SRS history), its fields and
    `detector_version` are refreshed, and puzzles no longer detected are deleted.
    A game without analysis ends up with no puzzles. Returns the number of puzzles.
    """
    game = session.get(Game, game_id)
    if game is None:
        raise ValueError(f"game {game_id} not found")
    rows = session.scalars(select(PlyAnalysis).where(PlyAnalysis.game_id == game_id)).all()
    candidates = detect_from_rows(rows, game.my_color, config) if rows else []

    plies = [c.ply for c in candidates]
    session.execute(
        delete(Puzzle).where(Puzzle.game_id == game_id, Puzzle.ply.not_in(plies))
        if plies
        else delete(Puzzle).where(Puzzle.game_id == game_id)
    )
    if candidates:
        values = [asdict(c) | {"user_id": game.user_id, "game_id": game_id} for c in candidates]
        stmt = insert(Puzzle).values(values)
        updatable = {k for k in values[0] if k not in ("user_id", "game_id", "ply")}
        # The verified line (app/lines.py) only depends on the position and the first move:
        # keep it while those are unchanged, else reset it so it gets regenerated.
        same_start = and_(
            Puzzle.fen == stmt.excluded.fen, Puzzle.best_move_uci == stmt.excluded.best_move_uci
        )
        keep_line = {
            "line": case((same_start, Puzzle.line), else_=null()),
            "line_version": case((same_start, Puzzle.line_version), else_=null()),
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=[Puzzle.game_id, Puzzle.ply],
            set_={k: stmt.excluded[k] for k in updatable} | keep_line | {"updated_at": func.now()},
        )
        session.execute(stmt)
    return len(candidates)


def analysed_game_ids(session: Session, user_id: int | None = None) -> list[int]:
    """Games that have stored analysis, oldest first."""
    stmt = select(PlyAnalysis.game_id).distinct()
    if user_id is not None:
        stmt = stmt.where(PlyAnalysis.user_id == user_id)
    return sorted(session.scalars(stmt).all())
