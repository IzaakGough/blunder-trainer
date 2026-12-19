"""Hand-built analysis rows for detector tests, specified in the MOVER's win% (no engine).

`row(...)` returns a dict shaped like a `ply_analyses` row, converting the mover-POV win%
numbers into White-POV centipawns, the way the worker stores them.
"""

from __future__ import annotations

import math
from typing import Any

K = 0.00368208
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def cp_for(win: float) -> int:
    """Centipawns (for the side whose win% this is) giving `win` under Lichess's formula."""
    return round(-math.log(100 / win - 1) / K)


def white_cp(color: str, mover_win: float) -> int:
    cp = cp_for(mover_win)
    return cp if color == "white" else -cp


def color_of(ply: int) -> str:
    return "white" if ply % 2 == 1 else "black"


def line(color: str, mover_win: float | None, move: str, *, mate: int | None = None) -> dict:
    """A multipv line; `mate` is from the MOVER's POV (converted to White POV)."""
    if mate is not None:
        white_mate = mate if color == "white" else -mate
        return {"move_uci": move, "move_san": move, "cp": None, "mate": white_mate, "pv": [move]}
    return {
        "move_uci": move,
        "move_san": move,
        "cp": white_cp(color, mover_win),
        "mate": None,
        "pv": [move, "h7h6", "a2a3"],
    }


def row(
    ply: int,
    before: float,
    after: float,
    *,
    second: float | None = 35.0,
    played: str = "a2a3",
    best: str = "e2e4",
    clock: float | None = 120.0,
    lines: list[dict] | None = None,
    after_mate: int | None = None,
) -> dict[str, Any]:
    """One ply. `before`/`after`/`second` are the mover's win%; lines[0] == before."""
    color = color_of(ply)
    if lines is None:
        lines = [line(color, before, best)]
        if second is not None:
            lines.append(line(color, second, "d2d4"))
    first = lines[0]
    after_cp: int | None = None
    white_after_mate = None
    if after_mate is not None:
        white_after_mate = after_mate if color == "white" else -after_mate
    else:
        after_cp = white_cp(color, after)
    return {
        "user_id": 1,
        "ply": ply,
        "color": color,
        "fen_before": f"fen-{ply}",
        "move_uci": played,
        "move_san": f"san-{played}",
        "eval_before_cp": first["cp"],
        "eval_before_mate": first["mate"],
        "eval_after_cp": after_cp,
        "eval_after_mate": white_after_mate,
        "depth": 18,
        "lines": lines,
        "clock_before": clock,
    }


def quiet(ply: int, win: float = 50.0) -> dict[str, Any]:
    """A ply where the mover played the best move and nothing changed."""
    return row(ply, win, win, played="e2e4", best="e2e4")
