"""Integration: real Stockfish over UCI at low depth. Skips if no binary is found
(CI installs one and sets REQUIRE_STOCKFISH=1; locally set STOCKFISH_PATH or unpack it
into .stockfish/ at the repo root)."""

import os

import chess
import pytest

from app.analysis import analyse_game
from app.config import get_settings
from app.engine import EngineConfig, StockfishEngine, find_stockfish
from tests.test_analysis import scholars_game

STOCKFISH = find_stockfish(get_settings().stockfish_path)
if STOCKFISH is None and os.environ.get("REQUIRE_STOCKFISH") == "1":
    raise RuntimeError("REQUIRE_STOCKFISH=1 but no stockfish binary was found")
pytestmark = pytest.mark.skipif(STOCKFISH is None, reason="stockfish binary not found")


@pytest.fixture(scope="module")
def engine():
    with StockfishEngine(EngineConfig(path=STOCKFISH, depth=8, threads=1, hash_mb=16)) as e:
        yield e


def test_stockfish_finds_mates_with_white_pov_scores(engine: StockfishEngine) -> None:
    assert "Stockfish" in engine.name

    # White to move: Ra8# (mate in 1 for White -> +1).
    res = engine.analyse(chess.Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1"))
    assert (res.lines[0].move_uci, res.lines[0].move_san) == ("a1a8", "Ra8#")
    assert (res.cp, res.mate) == (None, 1)
    assert res.depth >= 1
    assert 1 <= len(res.lines) <= 3
    assert res.lines[0].pv[0] == "a1a8"

    # Black to move: Ra1# (mate in 1 for Black -> -1, still White's POV).
    res = engine.analyse(chess.Board("r5k1/8/8/8/8/8/5PPP/6K1 b - - 0 1"))
    assert (res.lines[0].move_uci, res.mate) == ("a8a1", -1)

    # Rc8# again from White; multipv gives three distinct first moves.
    res = engine.analyse(chess.Board("k7/8/1K6/8/8/8/8/2R5 w - - 0 1"), multipv=3)
    assert (res.lines[0].move_san, res.mate) == ("Rc8#", 1)
    assert len({line.move_uci for line in res.lines}) == len(res.lines) == 3

    # A whole game through the real engine.
    rows = analyse_game(scholars_game(), engine)
    assert rows[-1]["eval_after_mate"] == 0  # final position is checkmate
    assert rows[-1]["eval_before_mate"] == 1  # White to move had mate in 1
    assert rows[-2]["move_san"] == "Nf6"
    assert rows[-2]["eval_after_mate"] == 1  # Black's Nf6?? allows mate in 1


def test_stockfish_verifies_a_multi_move_line(engine: StockfishEngine) -> None:
    from app.lines import LineConfig, build_line

    # Back-rank mate in 2: Rd8+ Rxd8 Rxd8#.
    fen = "r5k1/5ppp/8/8/8/8/3R1PPP/3R2K1 w - - 0 1"
    steps = build_line(engine, fen, "d2d8", LineConfig(depth=10))
    assert [s.san for s in steps] == ["Rd8+", "Rxd8", "Rxd8#"]

    # Fork then cash in: Nc7+ (king moves) Nxa8, and the line stops there.
    fen = "r3k3/7p/8/3N4/8/8/7P/4K3 w - - 0 1"
    steps = build_line(engine, fen, "d5c7", LineConfig(depth=10))
    assert [s.uci for s in steps][::2] == ["d5c7", "c7a8"]
    assert len(steps) == 3
