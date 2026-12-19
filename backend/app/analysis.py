"""Per-ply engine analysis of a game -> `ply_analyses` rows.

Every position of the game is analysed exactly once (N plies -> N + 1 positions, the last
one being the final position): ply i's `eval_after` is ply i+1's `eval_before`, and a
game-over final position is scored without the engine. Both sides' moves are stored, since
"missed opportunity" puzzles (#4) need the opponent's mistakes too.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

import chess
import chess.pgn
from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from app.engine import Engine, PositionEval
from app.models import Game, PlyAnalysis


class BadGameError(ValueError):
    """The stored PGN can't be replayed."""


def game_moves(pgn: str) -> tuple[chess.Board, list[chess.Move]]:
    parsed = chess.pgn.read_game(io.StringIO(pgn))
    if parsed is None:
        raise BadGameError("empty PGN")
    if parsed.errors:
        raise BadGameError(f"PGN errors: {parsed.errors[0]}")
    return parsed.board(), list(parsed.mainline_moves())


def clock_before(game: Game, index: int) -> float | None:
    """Mover's clock before 0-based ply `index`: their clock after their previous move, or
    the base time for their first move."""
    clocks = game.clocks or []
    if index >= 2:
        return clocks[index - 2] if index - 2 < len(clocks) else None
    return float(game.base_seconds) if game.base_seconds is not None else None


def analyse_game(
    game: Game,
    engine: Engine,
    *,
    on_position: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """Analyse every ply of `game`. Returns `ply_analyses` row dicts (not yet stored).

    `on_position(done, total)` is called after each engine position (heartbeats/progress);
    it may raise to abort.
    """
    board, moves = game_moves(game.pgn)
    total = len(moves) + 1
    evals: list[PositionEval] = []
    fens: list[str] = []
    for i in range(total):
        fens.append(board.fen())
        evals.append(engine.analyse(board))
        if on_position:
            on_position(i + 1, total)
        if i < len(moves):
            board.push(moves[i])

    rows = []
    replay = chess.Board(fens[0])
    for i, move in enumerate(moves):
        before, after = evals[i], evals[i + 1]
        rows.append(
            {
                "user_id": game.user_id,
                "game_id": game.id,
                "ply": i + 1,
                "color": "white" if replay.turn == chess.WHITE else "black",
                "fen_before": fens[i],
                "move_uci": move.uci(),
                "move_san": replay.san(move),
                "eval_before_cp": before.cp,
                "eval_before_mate": before.mate,
                "eval_after_cp": after.cp,
                "eval_after_mate": after.mate,
                "depth": before.depth,
                "lines": [line.to_json() for line in before.lines],
                "clock_before": clock_before(game, i),
            }
        )
        replay.push(move)
    return rows


def store_analysis(session: Session, game_id: int, rows: list[dict[str, Any]]) -> None:
    """Replace a game's stored analysis. Does not commit."""
    session.execute(delete(PlyAnalysis).where(PlyAnalysis.game_id == game_id))
    if rows:
        session.execute(insert(PlyAnalysis), rows)
