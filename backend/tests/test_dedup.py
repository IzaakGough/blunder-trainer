"""Dedup key normalisation (pure)."""

from __future__ import annotations

from app.dedup import dedup_key, normalise_fen

AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
EP_LEGAL = "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 3"


def test_move_counters_are_ignored() -> None:
    a = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"
    b = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 14 27"
    assert normalise_fen(a) == normalise_fen(b)
    assert normalise_fen(a) == "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq -"


def test_en_passant_square_without_a_legal_capture_is_ignored() -> None:
    assert normalise_fen(AFTER_E4) == normalise_fen(AFTER_E4.replace(" e3 ", " - "))
    assert normalise_fen(AFTER_E4).endswith(" b KQkq -")


def test_en_passant_square_with_a_legal_capture_matters() -> None:
    assert normalise_fen(EP_LEGAL).endswith(" b KQkq e3")
    assert normalise_fen(EP_LEGAL) != normalise_fen(EP_LEGAL.replace(" e3 ", " - "))


def test_castling_rights_and_side_to_move_matter() -> None:
    fen = "r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 10"
    assert normalise_fen(fen) != normalise_fen(fen.replace("KQkq", "Kkq"))
    assert normalise_fen(fen) != normalise_fen(fen.replace(" w ", " b "))


def test_key_includes_the_best_move() -> None:
    fen = "r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 10"
    assert dedup_key(fen, "e1g1") == dedup_key(fen.replace(" 0 10", " 3 40"), "e1g1")
    assert dedup_key(fen, "e1g1") != dedup_key(fen, "e1c1")
    assert dedup_key(fen, "e1g1") == "r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq -|e1g1"


def test_unparseable_fens_pass_through() -> None:
    assert normalise_fen("fen-11") == "fen-11"
