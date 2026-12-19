"""free practice + retirement: puzzle_attempts.mode, training_settings.retire_after_days

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "puzzle_attempts",
        sa.Column("mode", sa.String(length=10), nullable=False, server_default="session"),
    )
    op.create_check_constraint(
        "puzzle_attempts_mode", "puzzle_attempts", "mode IN ('session', 'practice')"
    )
    op.add_column(
        "training_settings",
        sa.Column("retire_after_days", sa.Integer(), nullable=False, server_default="120"),
    )
    op.create_check_constraint(
        "training_settings_retire_after_days", "training_settings", "retire_after_days >= 1"
    )


def downgrade() -> None:
    op.drop_constraint("training_settings_retire_after_days", "training_settings", type_="check")
    op.drop_column("training_settings", "retire_after_days")
    op.drop_constraint("puzzle_attempts_mode", "puzzle_attempts", type_="check")
    op.drop_column("puzzle_attempts", "mode")
