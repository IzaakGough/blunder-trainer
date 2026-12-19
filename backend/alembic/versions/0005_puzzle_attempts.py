"""puzzle attempts from the trainer

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "puzzle_attempts",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        # CASCADE: a puzzle the detector no longer produces takes its attempts with it.
        sa.Column(
            "puzzle_id",
            sa.Integer(),
            sa.ForeignKey("puzzles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("result", sa.String(10), nullable=False),
        sa.Column("time_taken_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "result IN ('correct', 'failed', 'revealed')", name="puzzle_attempts_result"
        ),
        sa.CheckConstraint("time_taken_ms >= 0", name="puzzle_attempts_time_taken"),
    )


def downgrade() -> None:
    op.drop_table("puzzle_attempts")
