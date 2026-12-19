"""analysis job queue and per-ply engine analysis

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _user_id() -> sa.Column:
    return sa.Column(
        "user_id",
        sa.Integer(),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def _game_id() -> sa.Column:
    return sa.Column(
        "game_id", sa.Integer(), sa.ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "analysis_jobs",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        _user_id(),
        _game_id(),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("worker_id", sa.String(128), nullable=True),
        sa.Column("engine", sa.String(64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("game_id"),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'done', 'failed')", name="analysis_jobs_status"
        ),
    )
    op.create_index("ix_analysis_jobs_status_id", "analysis_jobs", ["status", "id"])

    op.create_table(
        "ply_analyses",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        _user_id(),
        _game_id(),
        sa.Column("ply", sa.Integer(), nullable=False),
        sa.Column("color", sa.String(5), nullable=False),
        sa.Column("fen_before", sa.String(100), nullable=False),
        sa.Column("move_uci", sa.String(5), nullable=False),
        sa.Column("move_san", sa.String(10), nullable=False),
        sa.Column("eval_before_cp", sa.Integer(), nullable=True),
        sa.Column("eval_before_mate", sa.Integer(), nullable=True),
        sa.Column("eval_after_cp", sa.Integer(), nullable=True),
        sa.Column("eval_after_mate", sa.Integer(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("lines", postgresql.JSONB(), nullable=False),
        sa.Column("clock_before", sa.Float(), nullable=True),
        sa.UniqueConstraint("game_id", "ply"),
    )

    # Queue analysis for games imported before the queue existed.
    op.execute(
        "INSERT INTO analysis_jobs (user_id, game_id, status, attempts) "
        "SELECT user_id, id, 'pending', 0 FROM games ORDER BY played_at, id"
    )


def downgrade() -> None:
    op.drop_table("ply_analyses")
    op.drop_index("ix_analysis_jobs_status_id", table_name="analysis_jobs")
    op.drop_table("analysis_jobs")
