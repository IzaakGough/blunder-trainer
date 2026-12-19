"""Puzzle detector: stored per-ply analysis in -> puzzle candidates out.

This module is PURE: no database, no engine, no clock. `detect_puzzles` takes the analysed
plies of one game (both sides, any order) plus my colour and returns candidates. Persisting
them is `app/puzzles.py`'s job. Bump `DETECTOR_VERSION` whenever the rules or the default
thresholds change, so stored puzzles say which detector produced them.

Win% uses Lichess's logistic formula on centipawns, mate scores map to 100 / 0, and every
number is from the POV of the side being talked about (usually me). Stored evals are White
POV (see `PlyAnalysis`), so everything goes through `win_pct`.

Rules (thresholds in `DetectorConfig`), for each of MY plies:

* skip the opening: ply <= `skip_plies`
* skip time trouble: my clock before the move < `min_clock_seconds` (if the clock is known)
* the move I played is not the engine's best move, and my win% after the best move minus my
  win% after the move I played >= `min_drop`
* the answer is unique: best line's win% - 2nd line's win% >= `unique_gap` (no 2nd line,
  e.g. a single legal move -> no puzzle)
* the game wasn't already decided (see below)

Type:

* `missed_opportunity` if the opponent's previous move was itself a mistake (their win%
  dropped by >= `opponent_mistake_drop`, i.e. something good became available to me) and my
  reply failed to exploit it. "Already decided" is judged at the moment before THEIR mistake
  (I wasn't already > `decided_above`), and the puzzle position must not be lost for me
  (< `decided_below`). Judging it after their mistake would throw away exactly the classic
  case: they hang a piece (I jump to 95%) and I don't take it.
* `blunder` otherwise: my move dropped win% and the position before it was undecided
  (my win% within [`decided_below`, `decided_above`]).

A ply that qualifies as both (the opponent erred AND my move then lost win% vs best) is a
`missed_opportunity`: the lesson is "punish their mistake", and the solution is the same
move either way. Opponent plies never become puzzles; the puzzle position is always the FEN
before my move and the solution is the engine's best move there.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

DETECTOR_VERSION = 1

PuzzleType = Literal["blunder", "missed_opportunity"]
Color = Literal["white", "black"]


@dataclass(frozen=True)
class DetectorConfig:
    min_drop: float = 20.0  # win% lost by my move vs the best move
    unique_gap: float = 15.0  # best line win% minus 2nd line win%
    opponent_mistake_drop: float = 20.0  # opponent's win% drop that makes it "their mistake"
    decided_above: float = 90.0
    decided_below: float = 10.0
    skip_plies: int = 8  # plies 1..skip_plies are never puzzles
    min_clock_seconds: float = 10.0


DEFAULT_CONFIG = DetectorConfig()


@dataclass(frozen=True)
class Line:
    move_uci: str
    move_san: str
    cp: int | None
    mate: int | None
    pv: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ply:
    """One analysed ply, as stored in `ply_analyses` (evals White POV)."""

    ply: int
    color: Color
    fen_before: str
    move_uci: str
    move_san: str
    eval_before_cp: int | None
    eval_before_mate: int | None
    eval_after_cp: int | None
    eval_after_mate: int | None
    lines: tuple[Line, ...] = ()
    clock_before: float | None = None

    @classmethod
    def from_row(cls, row: Any) -> Ply:
        """Build from a `PlyAnalysis` ORM object or a dict with the same keys."""
        get = row.get if isinstance(row, Mapping) else lambda k: getattr(row, k)
        return cls(
            ply=get("ply"),
            color=get("color"),
            fen_before=get("fen_before"),
            move_uci=get("move_uci"),
            move_san=get("move_san"),
            eval_before_cp=get("eval_before_cp"),
            eval_before_mate=get("eval_before_mate"),
            eval_after_cp=get("eval_after_cp"),
            eval_after_mate=get("eval_after_mate"),
            lines=tuple(
                Line(
                    move_uci=ln["move_uci"],
                    move_san=ln["move_san"],
                    cp=ln.get("cp"),
                    mate=ln.get("mate"),
                    pv=tuple(ln.get("pv") or ()),
                )
                for ln in (get("lines") or ())
            ),
            clock_before=get("clock_before"),
        )


@dataclass(frozen=True)
class PuzzleCandidate:
    ply: int
    type: PuzzleType
    fen: str  # position before my move; I am to move
    my_color: Color
    best_move_uci: str
    best_move_san: str
    best_line: list[str]  # engine PV starting with the best move (UCI)
    played_move_uci: str
    played_move_san: str
    win_before: float  # my win% in the puzzle position
    win_after_played: float
    win_after_best: float
    prev_move_uci: str | None  # opponent's move that led to the position (for animation)
    detector_version: int = field(default=DETECTOR_VERSION)


# --- win% -----------------------------------------------------------------------------


def cp_to_win(cp: float) -> float:
    """Lichess's win% for the side the centipawns are from (0..100)."""
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def win_pct(cp: int | None, mate: int | None, *, pov: Color, white_to_move: bool) -> float:
    """Win% for `pov` from a White-POV eval. `white_to_move` only matters for `mate == 0`
    (the position is checkmate: the side to move has lost)."""
    if mate is not None:
        if mate == 0:
            white_wins = not white_to_move
        else:
            white_wins = mate > 0
        white = 100.0 if white_wins else 0.0
    elif cp is not None:
        white = cp_to_win(cp)
    else:
        raise ValueError("eval has neither cp nor mate")
    return white if pov == "white" else 100.0 - white


def _other(color: Color) -> Color:
    return "black" if color == "white" else "white"


# --- detection ------------------------------------------------------------------------


@dataclass(frozen=True)
class _MoveWin:
    """Win% bookkeeping for one ply, from the mover's POV."""

    before: float
    after: float
    best: float  # after the engine's best move (= lines[0]; falls back to `before`)
    second: float | None  # after the 2nd-best line, if there is one


def _move_win(p: Ply) -> _MoveWin:
    white_to_move = p.color == "white"
    before = win_pct(p.eval_before_cp, p.eval_before_mate, pov=p.color, white_to_move=white_to_move)
    after = win_pct(
        p.eval_after_cp, p.eval_after_mate, pov=p.color, white_to_move=not white_to_move
    )
    # Line evals are of the position after the line's move, so the opponent is to move.
    line_wins = [
        win_pct(ln.cp, ln.mate, pov=p.color, white_to_move=not white_to_move) for ln in p.lines
    ]
    best = line_wins[0] if line_wins else before
    second = line_wins[1] if len(line_wins) > 1 else None
    return _MoveWin(before=before, after=after, best=best, second=second)


def move_drop(p: Ply) -> float | None:
    """Win% the mover lost vs the engine's best move (mover's POV).

    None when there are no engine lines or the move played IS the best move. Shared by the
    detector and the stats page (app/stats.py), so "a blunder" means the same in both."""
    if not p.lines or p.move_uci == p.lines[0].move_uci:
        return None
    w = _move_win(p)
    return w.best - w.after


def is_blunder(p: Ply, config: DetectorConfig = DEFAULT_CONFIG) -> bool:
    """The move lost >= `config.min_drop` win% vs the best move: the detector's blunder
    threshold, without its other puzzle filters (opening, clock, unique answer, decided
    game). Counts blunders per game on the stats page (app/stats.py)."""
    drop = move_drop(p)
    return drop is not None and drop >= config.min_drop


def detect_puzzles(
    plies: Iterable[Ply], my_color: Color, config: DetectorConfig = DEFAULT_CONFIG
) -> list[PuzzleCandidate]:
    """Puzzle candidates for one game, ordered by ply. Pure and deterministic."""
    by_ply = {p.ply: p for p in plies}
    out: list[PuzzleCandidate] = []
    for n in sorted(by_ply):
        p = by_ply[n]
        if p.color != my_color:
            continue
        if (c := _candidate(p, by_ply.get(n - 1), my_color, config)) is not None:
            out.append(c)
    return out


def _candidate(
    p: Ply, prev: Ply | None, my_color: Color, cfg: DetectorConfig
) -> PuzzleCandidate | None:
    if p.ply <= cfg.skip_plies:
        return None
    if p.clock_before is not None and p.clock_before < cfg.min_clock_seconds:
        return None
    if (drop := move_drop(p)) is None or drop < cfg.min_drop:
        return None
    w = _move_win(p)
    if w.second is None or w.best - w.second < cfg.unique_gap:
        return None

    kind: PuzzleType | None = None
    if prev is not None and prev.color == _other(my_color):
        opp = _move_win(prev)
        if opp.before - opp.after >= cfg.opponent_mistake_drop:
            mine_before_their_mistake = 100.0 - opp.before
            if mine_before_their_mistake <= cfg.decided_above and w.before >= cfg.decided_below:
                kind = "missed_opportunity"
    if kind is None and cfg.decided_below <= w.before <= cfg.decided_above:
        kind = "blunder"
    if kind is None:
        return None

    best = p.lines[0]
    return PuzzleCandidate(
        ply=p.ply,
        type=kind,
        fen=p.fen_before,
        my_color=my_color,
        best_move_uci=best.move_uci,
        best_move_san=best.move_san,
        best_line=list(best.pv) or [best.move_uci],
        played_move_uci=p.move_uci,
        played_move_san=p.move_san,
        win_before=round(w.before, 1),
        win_after_played=round(w.after, 1),
        win_after_best=round(w.best, 1),
        prev_move_uci=prev.move_uci if prev is not None else None,
    )


def detect_from_rows(
    rows: Sequence[Any], my_color: Color, config: DetectorConfig = DEFAULT_CONFIG
) -> list[PuzzleCandidate]:
    """Convenience: `detect_puzzles` over `PlyAnalysis` rows / dicts."""
    return detect_puzzles((Ply.from_row(r) for r in rows), my_color, config)
