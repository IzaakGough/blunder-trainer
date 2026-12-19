"""verified multi-move puzzle lines + attempts' had_alternative

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("puzzles", sa.Column("line", postgresql.JSONB(), nullable=True))
    op.add_column("puzzles", sa.Column("line_version", sa.Integer(), nullable=True))
    op.add_column(
        "puzzle_attempts",
        sa.Column("had_alternative", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("puzzle_attempts", "had_alternative")
    op.drop_column("puzzles", "line_version")
    op.drop_column("puzzles", "line")
