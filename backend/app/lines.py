"""Verified multi-move puzzle lines, built offline with the engine (no engine while solving).

python -m app.lines --all          # every puzzle without a current line (backfill)
python -m app.lines --all --force  # regenerate every line
python -m app.lines --game 12 34   # puzzles of specific games

`build_line` starts at the puzzle position with the detector's best move and walks the
engine's line, re-analysing every position (the PV stored at analysis time is not reused):

* My moves: analyse with `multipv` lines. My first move is always kept (it's the puzzle).
  A later move is kept only if it is clearly the only good one: best line's win% minus the
  2nd line's >= `unique_gap` (the detector's), or no 2nd line (forced). When the best line
  is a mate, it is unique only if the 2nd line is not also a mate (a move that mates on the
  spot is always fine: the trainer accepts any mate). The first move that is not unique
  ends the line *before* it (and before the opponent reply that led to it).
* "Also winning" alternatives (stored per my move): other multipv moves whose win% for me
  is >= `also_winning_min` (70 by default, about +2.3 pawns). The trainer answers those with
  "good move, but there's a better one".
* Opponent replies: the engine's best move in the position after my move (multipv 1).
* The line stops after my move when: it mates, the game is over, I've made
  `max_my_moves` moves, or the advantage is cashed in: after the opponent's best reply,
  I'm up >= `cash_in_material` centipawns of material compared to the puzzle start, that
  reply is neither a capture nor a check (no recapture / counter-tactic pending), and my
  win% is still >= `winning_min`. The line always ends on my move.

Win% is the detector's (`app.detector.win_pct`). Bump `LINE_VERSION` when these rules or
defaults change; `python -m app.lines --all` regenerates lines older than it.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

import chess
import chess.engine
from sqlalchemy import ColumnElement, or_, select, true
from sqlalchemy.orm import Session, sessionmaker

from app.detector import DEFAULT_CONFIG, Color, win_pct
from app.engine import Engine, LineEval
from app.models import Puzzle

log = logging.getLogger("app.lines")

LINE_VERSION = 1

PIECE_VALUES = {
    chess.PAWN: 100,
    chess.KNIGHT: 300,
    chess.BISHOP: 300,
    chess.ROOK: 500,
    chess.QUEEN: 900,
}


@dataclass(frozen=True)
class LineConfig:
    max_my_moves: int = 4
    unique_gap: float = DEFAULT_CONFIG.unique_gap  # win%: best line minus 2nd line
    also_winning_min: float = 70.0  # win% for a non-best move to count as "also winning"
    cash_in_material: int = 200  # centipawns of material won vs the puzzle start
    winning_min: float = 70.0  # win% I must still have for the gain to count as cashed in
    multipv: int = 4  # lines per my-move analysis (>= 2: uniqueness needs the 2nd line)
    depth: int | None = None  # None: the engine's configured depth


DEFAULT_LINE_CONFIG = LineConfig()


@dataclass(frozen=True)
class LineStep:
    uci: str
    san: str
    alternatives: list[str] = field(default_factory=list)  # my plies only

    def to_json(self) -> dict:
        return {"uci": self.uci, "san": self.san, "alternatives": list(self.alternatives)}


def material(board: chess.Board, color: chess.Color) -> int:
    """Material balance from `color`'s POV, in centipawns."""
    return sum(
        PIECE_VALUES.get(p.piece_type, 0) * (1 if p.color == color else -1)
        for p in board.piece_map().values()
    )


def _win(line: LineEval, me: Color, board: chess.Board) -> float:
    # A line's eval is of the position after its move: the side not to move now moves next.
    return win_pct(line.cp, line.mate, pov=me, white_to_move=board.turn == chess.BLACK)


def _is_my_mate(line: LineEval, me: Color) -> bool:
    return line.mate is not None and (line.mate > 0) == (me == "white")


def _unique(lines: list[LineEval], me: Color, board: chess.Board, cfg: LineConfig) -> bool:
    if not lines:
        return False
    if len(lines) == 1:
        return True  # only one legal move (or the engine only sees one): forced
    best, second = lines[0], lines[1]
    if _mates_now(board, best.move_uci):
        return True
    if _is_my_mate(best, me):
        return not _is_my_mate(second, me)
    return _win(best, me, board) - _win(second, me, board) >= cfg.unique_gap


def _mates_now(board: chess.Board, uci: str) -> bool:
    b = board.copy(stack=False)
    b.push_uci(uci)
    return b.is_checkmate()


def build_line(
    engine: Engine,
    fen: str,
    first_move_uci: str,
    config: LineConfig = DEFAULT_LINE_CONFIG,
) -> list[LineStep]:
    """The verified line from `fen` (me to move) starting with `first_move_uci`."""
    board = chess.Board(fen)
    me: Color = "white" if board.turn == chess.WHITE else "black"
    start_material = material(board, board.turn)
    multipv = max(2, config.multipv)
    steps: list[LineStep] = []
    pending_reply: LineStep | None = None  # only kept if my next move is accepted
    my_moves = 0

    while True:
        res = engine.analyse(board, depth=config.depth, multipv=multipv)
        lines = res.lines
        if my_moves == 0:
            move_uci = first_move_uci
        else:
            if not _unique(lines, me, board, config):
                break
            move_uci = lines[0].move_uci
        alternatives = [
            ln.move_uci
            for ln in lines
            if ln.move_uci != move_uci and _win(ln, me, board) >= config.also_winning_min
        ]
        move = chess.Move.from_uci(move_uci)
        if pending_reply is not None:
            steps.append(pending_reply)
            pending_reply = None
        steps.append(LineStep(move_uci, board.san(move), alternatives))
        board.push(move)
        my_moves += 1
        if board.is_game_over(claim_draw=False) or my_moves >= config.max_my_moves:
            break

        reply_res = engine.analyse(board, depth=config.depth, multipv=1)
        if not reply_res.lines:
            break
        reply = chess.Move.from_uci(reply_res.lines[0].move_uci)
        quiet_reply = not board.is_capture(reply) and not board.gives_check(reply)
        reply_san = board.san(reply)
        win_after_reply = _win(reply_res.lines[0], me, board)
        board.push(reply)
        gained = material(board, chess.WHITE if me == "white" else chess.BLACK) - start_material
        if (
            gained >= config.cash_in_material
            and quiet_reply
            and win_after_reply >= config.winning_min
        ):
            break
        if board.is_game_over(claim_draw=False):
            break
        pending_reply = LineStep(reply.uci(), reply_san)
    return steps


def needs_line(force: bool = False) -> ColumnElement[bool]:
    """SQL filter: puzzles whose line is missing or older than LINE_VERSION."""
    if force:
        return true()
    return or_(Puzzle.line_version.is_(None), Puzzle.line_version < LINE_VERSION)


def generate_lines(
    session: Session,
    engine: Engine,
    *,
    game_ids: list[int] | None = None,
    force: bool = False,
    config: LineConfig = DEFAULT_LINE_CONFIG,
    should_stop: Callable[[], bool] = lambda: False,
) -> int:
    """Build and store lines for puzzles that need one (all, or of `game_ids`).
    Commits after each puzzle (engine work is slow; keep what's done). Returns the count."""
    stmt = select(Puzzle.id).where(needs_line(force)).order_by(Puzzle.id)
    if game_ids is not None:
        stmt = stmt.where(Puzzle.game_id.in_(game_ids))
    done = 0
    for pid in session.scalars(stmt).all():
        if should_stop():
            break
        puzzle = session.get(Puzzle, pid)
        if puzzle is None:
            continue
        store_line(puzzle, engine, config)
        session.commit()
        done += 1
    return done


def backfill_one(
    session: Session, engine: Engine, config: LineConfig = DEFAULT_LINE_CONFIG
) -> int | None:
    """Generate the line of one puzzle lacking a current one (newest first) and commit.
    The row is locked (SKIP LOCKED) so concurrent workers pick different puzzles.
    Returns its id, or None if every puzzle has a current line."""
    puzzle = session.scalars(
        select(Puzzle)
        .where(needs_line())
        .order_by(Puzzle.id.desc())
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if puzzle is None:
        return None
    store_line(puzzle, engine, config)
    session.commit()
    return puzzle.id


def store_line(puzzle: Puzzle, engine: Engine, config: LineConfig = DEFAULT_LINE_CONFIG) -> None:
    """Build `puzzle`'s line and set it (no commit). Engine errors propagate (transient);
    anything else (a bad position/move) is logged and stored as "no line" at the current
    version, so the puzzle falls back to its single best move instead of being retried."""
    try:
        steps = build_line(engine, puzzle.fen, puzzle.best_move_uci, config)
    except (chess.engine.EngineError, chess.engine.EngineTerminatedError):
        raise
    except ValueError:
        log.exception("puzzle %s: could not build a line", puzzle.id)
        puzzle.line = None
    else:
        puzzle.line = [s.to_json() for s in steps]
    puzzle.line_version = LINE_VERSION


def run(
    factory: sessionmaker[Session],
    engine: Engine,
    game_ids: list[int] | None = None,
    force: bool = False,
) -> int:
    with factory() as session:
        return generate_lines(session, engine, game_ids=game_ids, force=force)


def main(argv: list[str] | None = None) -> None:
    from app.db import get_engine
    from app.engine import EngineConfig, StockfishEngine

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="every puzzle")
    group.add_argument("--game", type=int, nargs="+", metavar="ID", help="specific game ids")
    parser.add_argument("--force", action="store_true", help="regenerate up-to-date lines too")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    with StockfishEngine(EngineConfig.from_settings()) as engine:
        n = run(factory, engine, None if args.all else args.game, args.force)
    log.info("lines v%s: generated %s", LINE_VERSION, n)


if __name__ == "__main__":
    main()
