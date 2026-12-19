"""Puzzle dedup key: the same mistake in different games is one puzzle (pure; no database).

Key = normalised position + best move. The position keeps what makes it the same chess
problem (board, side to move, castling rights, an en passant square only when an en passant
capture is actually legal) and drops the halfmove/fullmove counters. Used by
`app.puzzles.detect_for_game` and by migration 0007, so changing it needs a migration that
re-keys (and re-collapses) existing puzzles.
"""

from __future__ import annotations

import chess


def normalise_fen(fen: str) -> str:
    """FEN without move counters and with the ep square only if an ep capture is legal.

    Strings python-chess cannot parse (only seen in synthetic test data) are returned as is.
    """
    try:
        board = chess.Board(fen)
    except ValueError:
        return fen
    return " ".join(board.fen(en_passant="legal").split(" ")[:4])


def dedup_key(fen: str, best_move_uci: str) -> str:
    return f"{normalise_fen(fen)}|{best_move_uci}"
