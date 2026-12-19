"""puzzles found by the detector

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "puzzles",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "game_id",
            sa.Integer(),
            sa.ForeignKey("games.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("ply", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("fen", sa.String(100), nullable=False),
        sa.Column("my_color", sa.String(5), nullable=False),
        sa.Column("best_move_uci", sa.String(5), nullable=False),
        sa.Column("best_move_san", sa.String(10), nullable=False),
        sa.Column("best_line", postgresql.JSONB(), nullable=False),
        sa.Column("played_move_uci", sa.String(5), nullable=False),
        sa.Column("played_move_san", sa.String(10), nullable=False),
        sa.Column("win_before", sa.Float(), nullable=False),
        sa.Column("win_after_played", sa.Float(), nullable=False),
        sa.Column("win_after_best", sa.Float(), nullable=False),
        sa.Column("prev_move_uci", sa.String(5), nullable=True),
        sa.Column("detector_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("game_id", "ply"),
        sa.CheckConstraint("type IN ('blunder', 'missed_opportunity')", name="puzzles_type"),
    )


def downgrade() -> None:
    op.drop_table("puzzles")
