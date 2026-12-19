"""A deterministic stand-in for Stockfish (no binary needed)."""

from collections.abc import Sequence

import chess

from app.engine import LineEval, PositionEval, terminal_eval

VALUES = {chess.PAWN: 100, chess.KNIGHT: 300, chess.BISHOP: 300, chess.ROOK: 500, chess.QUEEN: 900}


def material(board: chess.Board) -> int:
    """White-POV material balance in centipawns."""
    return sum(
        VALUES.get(p.piece_type, 0) * (1 if p.color == chess.WHITE else -1)
        for p in board.piece_map().values()
    )


class FakeEngine:
    name = "FakeFish 1"

    def __init__(self, multipv: int = 3, fail_on_call: int | None = None):
        self.multipv = multipv
        self.fail_on_call = fail_on_call
        self.calls: list[str] = []
        self.closed = False

    def analyse(
        self,
        board: chess.Board,
        *,
        depth: int | None = None,
        multipv: int | None = None,
        root_moves: Sequence[chess.Move] | None = None,
    ) -> PositionEval:
        self.calls.append(board.fen())
        if self.fail_on_call is not None and len(self.calls) >= self.fail_on_call:
            raise RuntimeError("engine exploded")
        if (done := terminal_eval(board)) is not None:
            return done
        base = material(board)
        moves = sorted(board.legal_moves, key=lambda m: m.uci())[: multipv or self.multipv]
        lines = [
            LineEval(
                move_uci=m.uci(),
                move_san=board.san(m),
                cp=base - 10 * i,
                mate=None,
                pv=[m.uci()],
            )
            for i, m in enumerate(moves)
        ]
        return PositionEval(cp=base, mate=None, depth=depth or 12, lines=lines)

    def close(self) -> None:
        self.closed = True
