"""Detector unit tests on hand-built analysis rows: no engine, no DB."""

from dataclasses import replace

import pytest

from app.detector import (
    DEFAULT_CONFIG,
    DETECTOR_VERSION,
    Ply,
    cp_to_win,
    detect_from_rows,
    win_pct,
)
from tests.detector_fixtures import line, quiet, row


def detect(rows, my_color="white", config=DEFAULT_CONFIG):
    return detect_from_rows(rows, my_color, config)


def only(rows, my_color="white", config=DEFAULT_CONFIG):
    found = detect(rows, my_color, config)
    assert len(found) == 1, found
    return found[0]


# --- win% -----------------------------------------------------------------------------


def test_win_pct_lichess_formula() -> None:
    assert cp_to_win(0) == 50
    assert cp_to_win(100) == pytest.approx(59.1, abs=0.05)
    assert cp_to_win(-300) == pytest.approx(100 - cp_to_win(300))
    assert win_pct(300, None, pov="white", white_to_move=True) == pytest.approx(75.1, abs=0.05)
    assert win_pct(300, None, pov="black", white_to_move=True) == pytest.approx(24.9, abs=0.05)


def test_win_pct_mate_scores() -> None:
    assert win_pct(None, 3, pov="white", white_to_move=True) == 100
    assert win_pct(None, 3, pov="black", white_to_move=True) == 0
    assert win_pct(None, -2, pov="black", white_to_move=False) == 100
    # mate == 0: the side to move is checkmated.
    assert win_pct(None, 0, pov="white", white_to_move=False) == 100
    assert win_pct(None, 0, pov="white", white_to_move=True) == 0
    assert win_pct(None, 0, pov="black", white_to_move=True) == 100


# --- blunder ----------------------------------------------------------------------------


def blunder_game(**kw):
    """Quiet game; at ply 11 (White, me) I drop 60 -> 30 with best clearly unique."""
    rows = [quiet(n) for n in range(1, 11)]
    rows.append(row(11, 60, 30, **kw))
    rows.append(quiet(12, 70))
    return rows


def test_blunder_is_detected_with_full_details() -> None:
    p = only(blunder_game())
    assert p.type == "blunder"
    assert (p.ply, p.fen, p.my_color) == (11, "fen-11", "white")
    assert (p.best_move_uci, p.best_move_san) == ("e2e4", "e2e4")
    assert p.best_line == ["e2e4", "h7h6", "a2a3"]
    assert (p.played_move_uci, p.played_move_san) == ("a2a3", "san-a2a3")
    assert p.win_before == pytest.approx(60, abs=0.2)
    assert p.win_after_best == pytest.approx(60, abs=0.2)
    assert p.win_after_played == pytest.approx(30, abs=0.2)
    assert p.prev_move_uci == "e2e4"  # opponent's ply 10
    assert p.detector_version == DETECTOR_VERSION


def test_blunder_from_blacks_point_of_view() -> None:
    # I'm Black. Ply 12 (Black): my win% 60 -> 30, i.e. White-POV evals go down for White.
    rows = [quiet(n) for n in range(1, 12)] + [row(12, 60, 30)]
    assert rows[-1]["eval_before_cp"] < 0 < rows[-1]["eval_after_cp"]  # White POV storage
    p = only(rows, my_color="black")
    assert (p.type, p.ply, p.my_color) == ("blunder", 12, "black")
    assert p.win_before == pytest.approx(60, abs=0.2)
    assert p.win_after_played == pytest.approx(30, abs=0.2)
    # The same game seen as White yields nothing: opponent plies never become puzzles.
    assert detect(rows, my_color="white") == []


def test_opponent_plies_never_become_puzzles() -> None:
    rows = [quiet(n) for n in range(1, 13)]
    rows[11] = row(12, 60, 10)  # Black (the opponent) blunders horribly at ply 12
    assert detect(rows, my_color="white") == []


def test_playing_the_best_move_is_never_a_puzzle() -> None:
    assert detect(blunder_game(played="e2e4")) == []


# --- each rule ---------------------------------------------------------------------------


@pytest.mark.parametrize(("after", "found"), [(40.5, False), (39.5, True), (10, True)])
def test_rule_min_win_drop(after: float, found: bool) -> None:
    rows = [quiet(n) for n in range(1, 11)] + [row(11, 60, after)]
    assert bool(detect(rows)) is found


@pytest.mark.parametrize(("second", "found"), [(50, False), (46, False), (44, True)])
def test_rule_unique_answer_gap(second: float, found: bool) -> None:
    # best 60 vs 2nd 50 or 46: gap < 15, two moves are about equally good -> no puzzle.
    assert bool(detect(blunder_game(second=second))) is found


def test_rule_unique_answer_needs_a_second_line() -> None:
    # Only one legal move (one line): nothing to find.
    assert detect(blunder_game(second=None)) == []


@pytest.mark.parametrize(("before", "found"), [(91, False), (89.5, True)])
def test_rule_skip_won_positions(before: float, found: bool) -> None:
    rows = [quiet(n) for n in range(1, 11)] + [row(11, before, before - 30, second=before - 40)]
    assert bool(detect(rows)) is found


def test_rule_skip_lost_positions() -> None:
    rows = [quiet(n) for n in range(1, 11)] + [row(11, 8, 0.5, second=0.1)]
    cfg = replace(DEFAULT_CONFIG, min_drop=5, unique_gap=5)
    assert detect(rows, config=cfg) == []  # 8% < 10%: already lost
    assert detect(rows, config=replace(cfg, decided_below=5))


@pytest.mark.parametrize(("ply", "found"), [(7, False), (9, True)])
def test_rule_skip_opening_plies(ply: int, found: bool) -> None:
    rows = [quiet(n) for n in range(1, ply)] + [row(ply, 60, 30)]
    assert bool(detect(rows)) is found


def test_rule_skip_opening_boundary_is_inclusive() -> None:
    rows = [quiet(n) for n in range(1, 8)] + [row(8, 60, 30)]
    assert detect(rows, my_color="black") == []
    assert detect(rows, my_color="black", config=replace(DEFAULT_CONFIG, skip_plies=7))


@pytest.mark.parametrize(("clock", "found"), [(9.9, False), (10.0, True), (None, True)])
def test_rule_skip_time_trouble(clock: float | None, found: bool) -> None:
    assert bool(detect(blunder_game(clock=clock))) is found


# --- missed opportunity -------------------------------------------------------------------


def missed_game(opp_before: float, opp_after: float, mine_after: float, *, second=None):
    """Opponent (Black) moves at ply 10 going opp_before -> opp_after (their POV); then I
    (White) am at 100 - opp_after and play a move leaving me at mine_after."""
    mine = 100 - opp_after
    rows = [quiet(n) for n in range(1, 10)]
    rows.append(row(10, opp_before, opp_after, played="g8f6"))
    rows.append(row(11, mine, mine_after, second=second if second is not None else mine - 25))
    return rows


def test_missed_opportunity_hung_piece_i_did_not_take() -> None:
    # They hang a piece: I'm at 95%, far "decided", but the game wasn't decided before their
    # mistake (50%), so this is the classic missed opportunity.
    p = only(missed_game(50, 5, 55))
    assert p.type == "missed_opportunity"
    assert (p.ply, p.fen, p.prev_move_uci) == (11, "fen-11", "g8f6")
    assert p.win_before == pytest.approx(95, abs=0.2)
    assert p.win_after_played == pytest.approx(55, abs=0.2)


def test_both_qualify_is_classified_as_missed_opportunity() -> None:
    # Their mistake takes me 50 -> 75 and my reply drops me to 40: my move is a blunder by
    # itself too (75 is undecided), but the puzzle is "punish their mistake".
    p = only(missed_game(50, 25, 40))
    assert p.type == "missed_opportunity"


def test_small_opponent_slip_makes_it_a_plain_blunder() -> None:
    # Their move cost them only 15 (< 20): not a mistake, so my drop is a blunder.
    p = only(missed_game(50, 35, 30))
    assert p.type == "blunder"


def test_missed_opportunity_skipped_when_already_winning_before_their_mistake() -> None:
    # I was at 93% before their mistake (decided already); after it 99%; my reply -> 60.
    assert detect(missed_game(7, 1, 60, second=60)) == []


def test_missed_opportunity_respects_the_other_rules() -> None:
    rows = missed_game(50, 5, 55)
    rows[-1]["clock_before"] = 5.0
    assert detect(rows) == []
    rows = missed_game(50, 5, 85)  # I still kept most of it: drop 10 < 20
    assert detect(rows) == []


# --- mates ------------------------------------------------------------------------------


def mate_rows(opp_before: float = 50, opp_after: float = 50):
    """Ply 10: opponent goes opp_before -> opp_after; ply 11: I have mate in 2 (100%)
    but play a move leaving me at 50%."""
    rows = [quiet(n) for n in range(1, 10)]
    rows.append(row(10, opp_before, opp_after, played="g8f6"))
    rows.append(
        row(11, 0, 50, lines=[line("white", None, "d1h5", mate=2), line("white", 60, "d2d4")])
    )
    return rows


def test_missed_mate_after_opponent_mistake() -> None:
    p = only(mate_rows(opp_before=50, opp_after=50 - 30))
    assert (p.type, p.best_move_uci, p.win_before, p.win_after_best) == (
        "missed_opportunity",
        "d1h5",
        100,
        100,
    )
    assert p.win_after_played == pytest.approx(50, abs=0.2)


def test_mate_already_on_the_board_counts_as_decided() -> None:
    # Mate was available before the opponent's (quiet) move: 100% > 90%, already decided.
    assert detect(mate_rows()) == []
    assert only(mate_rows(), config=replace(DEFAULT_CONFIG, decided_above=100)).type == "blunder"


def test_mate_for_black_uses_black_pov() -> None:
    # I'm Black with mate in 1 (White-POV mate = -1); I play something else -> 55%.
    rows = [quiet(n) for n in range(1, 12)]
    rows.append(
        row(12, 0, 55, lines=[line("black", None, "d8h4", mate=1), line("black", 70, "e7e5")])
    )
    assert rows[-1]["eval_before_mate"] == -1
    found = detect(rows, my_color="black", config=replace(DEFAULT_CONFIG, decided_above=100))
    assert [(p.best_move_uci, p.win_before, p.win_after_played) for p in found] == [
        ("d8h4", 100, pytest.approx(55, abs=0.2))
    ]


def test_two_mating_lines_are_not_unique() -> None:
    rows = [quiet(n) for n in range(1, 11)]
    rows.append(
        row(
            11,
            0,
            40,
            lines=[line("white", None, "d1h5", mate=1), line("white", None, "d1f7", mate=3)],
        )
    )
    assert detect(rows, config=replace(DEFAULT_CONFIG, decided_above=100)) == []


def test_allowing_a_mate_is_a_blunder() -> None:
    # Before: 60%; my move allows mate in 2 for Black (White-POV mate -2) -> 0%.
    rows = [quiet(n) for n in range(1, 11)] + [row(11, 60, 0, after_mate=-2)]
    p = only(rows)
    assert (p.type, p.win_after_played) == ("blunder", 0)


def test_delivering_checkmate_is_not_a_drop() -> None:
    # eval_after mate == 0 with Black to move: Black is mated, my win% is 100.
    rows = [quiet(n) for n in range(1, 11)] + [row(11, 60, 0, after_mate=0)]
    assert detect(rows) == []


# --- misc ------------------------------------------------------------------------------


def test_config_thresholds_are_used() -> None:
    rows = [quiet(n) for n in range(1, 11)] + [row(11, 60, 45)]
    assert detect(rows) == []  # drop 15 < 20
    assert detect(rows, config=replace(DEFAULT_CONFIG, min_drop=10))


def test_from_row_accepts_dicts_and_order_does_not_matter() -> None:
    rows = blunder_game()
    assert detect(list(reversed(rows))) == detect(rows)
    assert Ply.from_row(rows[0]).color == "white"
