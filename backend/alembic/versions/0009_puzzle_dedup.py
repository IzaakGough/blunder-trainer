"""Dedup puzzles (normalised position + best move) with per-game occurrences

Every existing puzzle becomes one occurrence. Puzzles with the same dedup key are collapsed
into the one with the lowest id: occurrences and attempts move onto it, its display fields
are copied from the puzzle of the most recently played game (the canonical occurrence), and
its SRS state is replayed from the merged attempts. The verified line (#7) depends only on
the position and best move, which the dedup key fixes, so the survivor keeps the newest
generated line of the group, and the earliest report (#12) if any of them was reported.
Historical duplicates are not counted as repeat-mistake lapses.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Columns not copied from the canonical duplicate onto the surviving puzzle.
_KEEP = {
    "id",
    "user_id",
    "created_at",
    "dedup_key",
    "line",
    "line_version",
    "reported_at",
    "report_reason",
}


def upgrade() -> None:
    op.create_table(
        "puzzle_occurrences",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "puzzle_id",
            sa.Integer(),
            sa.ForeignKey("puzzles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "game_id", sa.Integer(), sa.ForeignKey("games.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("ply", sa.Integer(), nullable=False),
        sa.Column("played_move_uci", sa.String(5), nullable=False),
        sa.Column("played_move_san", sa.String(10), nullable=False),
        sa.Column("win_before", sa.Float(), nullable=False),
        sa.Column("win_after_played", sa.Float(), nullable=False),
        sa.Column("win_after_best", sa.Float(), nullable=False),
        sa.Column("caused_lapse", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("game_id", "ply"),
    )
    op.add_column("puzzles", sa.Column("dedup_key", sa.String(120), nullable=True))
    op.execute(
        """
        INSERT INTO puzzle_occurrences (user_id, puzzle_id, game_id, ply, played_move_uci,
            played_move_san, win_before, win_after_played, win_after_best, created_at)
        SELECT user_id, id, game_id, ply, played_move_uci, played_move_san, win_before,
            win_after_played, win_after_best, created_at FROM puzzles
        """
    )
    # Uniqueness per (game, ply) now lives on occurrences.
    op.drop_constraint("puzzles_game_id_ply_key", "puzzles", type_="unique")
    _key_and_collapse()
    op.alter_column("puzzles", "dedup_key", nullable=False)
    op.create_unique_constraint(
        "puzzles_user_id_dedup_key_key", "puzzles", ["user_id", "dedup_key"]
    )


def _key_and_collapse() -> None:
    from app.dedup import dedup_key  # pure (python-chess only), safe to use from a migration
    from app.srs import replay

    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT p.id, p.user_id, p.fen, p.best_move_uci FROM puzzles p"
            " JOIN games g ON g.id = p.game_id ORDER BY g.played_at DESC, g.id DESC, p.ply DESC"
        )
    ).all()
    groups: dict[tuple[int, str], list[int]] = {}  # most recent game first
    for pid, user_id, fen, best in rows:
        key = dedup_key(fen, best)
        conn.execute(
            sa.text("UPDATE puzzles SET dedup_key = :k WHERE id = :p"), {"k": key, "p": pid}
        )
        groups.setdefault((user_id, key), []).append(pid)

    names = {c["name"] for c in sa.inspect(conn).get_columns("puzzles")}
    columns = sorted(names - _KEEP)
    copy = ", ".join(f"{c} = src.{c}" for c in columns)
    for (user_id, _), ids in groups.items():
        if len(ids) == 1:
            continue
        survivor, canonical, dupes = min(ids), ids[0], [i for i in ids if i != min(ids)]
        params = {"s": survivor, "d": dupes}
        if canonical != survivor:
            conn.execute(
                sa.text(
                    f"UPDATE puzzles SET {copy} FROM puzzles src"
                    " WHERE puzzles.id = :s AND src.id = :c"
                ),
                {"s": survivor, "c": canonical},
            )
        if "line_version" in names:
            conn.execute(
                sa.text(
                    "UPDATE puzzles SET line = src.line, line_version = src.line_version FROM"
                    " (SELECT line, line_version FROM puzzles WHERE id = ANY(:ids)"
                    "  AND line_version IS NOT NULL ORDER BY line_version DESC LIMIT 1) src"
                    " WHERE puzzles.id = :s"
                ),
                {"s": survivor, "ids": ids},
            )
        if "reported_at" in names:
            conn.execute(
                sa.text(
                    "UPDATE puzzles SET reported_at = src.reported_at,"
                    " report_reason = src.report_reason FROM"
                    " (SELECT reported_at, report_reason FROM puzzles WHERE id = ANY(:ids)"
                    "  AND reported_at IS NOT NULL ORDER BY reported_at LIMIT 1) src"
                    " WHERE puzzles.id = :s"
                ),
                {"s": survivor, "ids": ids},
            )
        for table in ("puzzle_occurrences", "puzzle_attempts"):
            conn.execute(
                sa.text(f"UPDATE {table} SET puzzle_id = :s WHERE puzzle_id = ANY(:d)"), params
            )
        conn.execute(
            sa.text("DELETE FROM puzzle_srs WHERE puzzle_id = :s OR puzzle_id = ANY(:d)"), params
        )
        conn.execute(sa.text("DELETE FROM puzzles WHERE id = ANY(:d)"), params)
        reviews = conn.execute(
            sa.text(
                "SELECT grade, created_at FROM puzzle_attempts WHERE puzzle_id = :s"
                " ORDER BY created_at, id"
            ),
            params,
        ).all()
        s = replay([(g, at) for g, at in reviews])
        if s is None:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO puzzle_srs (puzzle_id, user_id, state, stability, difficulty,"
                " due, last_review, reps, lapses) VALUES (:p, :u, :state, :stab, :diff,"
                " :due, :last, :reps, :lapses)"
            ),
            {
                "p": survivor,
                "u": user_id,
                "state": s.state,
                "stab": s.stability,
                "diff": s.difficulty,
                "due": s.due,
                "last": s.last_review,
                "reps": s.reps,
                "lapses": s.lapses,
            },
        )


def downgrade() -> None:
    # Lossy: collapsed duplicates stay collapsed (one puzzle per key).
    op.drop_constraint("puzzles_user_id_dedup_key_key", "puzzles", type_="unique")
    op.create_unique_constraint("puzzles_game_id_ply_key", "puzzles", ["game_id", "ply"])
    op.drop_column("puzzles", "dedup_key")
    op.drop_table("puzzle_occurrences")
