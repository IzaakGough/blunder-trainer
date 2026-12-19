"""games, import settings and sync state

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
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


def upgrade() -> None:
    op.create_table(
        "games",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        _user_id(),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("external_id", sa.String(64), nullable=False),
        sa.Column("url", sa.String(255), nullable=False),
        sa.Column("played_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("variant", sa.String(32), nullable=False),
        sa.Column("speed", sa.String(16), nullable=False),
        sa.Column("rated", sa.Boolean(), nullable=False),
        sa.Column("time_control", sa.String(32), nullable=False),
        sa.Column("base_seconds", sa.Integer(), nullable=True),
        sa.Column("increment_seconds", sa.Integer(), nullable=True),
        sa.Column("my_color", sa.String(5), nullable=False),
        sa.Column("my_name", sa.String(64), nullable=False),
        sa.Column("opponent_name", sa.String(64), nullable=False),
        sa.Column("my_rating", sa.Integer(), nullable=True),
        sa.Column("opponent_rating", sa.Integer(), nullable=True),
        sa.Column("result", sa.String(8), nullable=False),
        sa.Column("outcome", sa.String(4), nullable=False),
        sa.Column("pgn", sa.Text(), nullable=False),
        sa.Column("clocks", sa.ARRAY(sa.Float()), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "source", "external_id"),
    )
    op.create_table(
        "import_settings",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        _user_id(),
        sa.Column("speeds", sa.ARRAY(sa.String(16)), nullable=False),
        sa.Column("rated", sa.Boolean(), nullable=False),
        sa.Column("casual", sa.Boolean(), nullable=False),
        sa.Column("initial_days", sa.Integer(), nullable=False),
        sa.Column("initial_max_games", sa.Integer(), nullable=False),
        sa.UniqueConstraint("user_id"),
    )
    op.create_table(
        "sync_state",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        _user_id(),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("last_played_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "source"),
    )


def downgrade() -> None:
    op.drop_table("sync_state")
    op.drop_table("import_settings")
    op.drop_table("games")
