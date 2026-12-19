"""Per-ply analysis with a fake engine (no Stockfish, no DB)."""

import pytest

from app.analysis import BadGameError, analyse_game, clock_before
from app.models import Game
from tests.fake_engine import FakeEngine

# Scholar's mate: 7 plies, ends in checkmate.
SCHOLARS_PGN = """[Event "Casual game"]
[Result "1-0"]

1. e4 { [%clk 0:05:00] } 1... e5 { [%clk 0:04:58] } 2. Bc4 { [%clk 0:04:55] }
2... Nc6 { [%clk 0:04:50] } 3. Qh5 { [%clk 0:04:51] } 3... Nf6 { [%clk 0:04:30] }
4. Qxf7# { [%clk 0:04:49] } 1-0
"""
SCHOLARS_CLOCKS = [300.0, 298.0, 295.0, 290.0, 291.0, 270.0, 289.0]


def scholars_game(**overrides) -> Game:
    fields = (
        dict(id=42, user_id=1, pgn=SCHOLARS_PGN, clocks=SCHOLARS_CLOCKS, base_seconds=300)
        | overrides
    )
    return Game(**fields)


def test_every_position_is_analysed_exactly_once() -> None:
    engine = FakeEngine()
    rows = analyse_game(scholars_game(), engine)
    assert len(rows) == 7
    # 7 plies -> 8 positions (including the final one), no position analysed twice.
    assert len(engine.calls) == 8
    assert len(set(engine.calls)) == 8
    assert [r["ply"] for r in rows] == list(range(1, 8))


def test_rows_hold_moves_evals_and_lines() -> None:
    rows = analyse_game(scholars_game(), FakeEngine())
    first = rows[0]
    assert first["fen_before"] == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    assert (first["color"], first["move_uci"], first["move_san"]) == ("white", "e2e4", "e4")
    assert rows[1]["color"] == "black"
    assert len(first["lines"]) == 3
    assert set(first["lines"][0]) == {"move_uci", "move_san", "cp", "mate", "pv"}
    assert first["eval_before_cp"] == first["lines"][0]["cp"]
    assert (first["user_id"], first["game_id"], first["depth"]) == (1, 42, 12)
    # eval_after of ply i is eval_before of ply i+1.
    for a, b in zip(rows, rows[1:], strict=False):
        assert (a["eval_after_cp"], a["eval_after_mate"]) == (
            b["eval_before_cp"],
            b["eval_before_mate"],
        )
    assert rows[6]["move_san"] == "Qxf7#"
    assert rows[6]["eval_before_cp"] == 0


def test_checkmate_final_position_is_mate_zero() -> None:
    last = analyse_game(scholars_game(), FakeEngine())[-1]
    assert (last["eval_after_cp"], last["eval_after_mate"]) == (None, 0)


def test_clock_before_each_move() -> None:
    rows = analyse_game(scholars_game(), FakeEngine())
    # First move of each side: base time. Later: own clock after own previous move.
    assert [r["clock_before"] for r in rows] == [300, 300, 300.0, 298.0, 295.0, 290.0, 291.0]


def test_clock_before_unknown() -> None:
    game = scholars_game(clocks=[], base_seconds=None)
    assert [clock_before(game, i) for i in range(4)] == [None, None, None, None]


def test_bad_pgn_is_rejected() -> None:
    with pytest.raises(BadGameError):
        analyse_game(scholars_game(pgn="1. e4 e5 2. Ke3 Ke6 3. Qxx9"), FakeEngine())
