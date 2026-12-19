"""report bad puzzles: reported_at + report_reason on puzzles

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("puzzles", sa.Column("reported_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("puzzles", sa.Column("report_reason", sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column("puzzles", "report_reason")
    op.drop_column("puzzles", "reported_at")
