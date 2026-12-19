"""FSRS spaced repetition: attempt grades, per-puzzle SRS state, training settings

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing attempts get the grade their result + time implies (default 10s / 60s
    # thresholds, no "also good" info). Their schedule is then rebuilt from them below.
    op.add_column("puzzle_attempts", sa.Column("grade", sa.SmallInteger(), nullable=True))
    op.execute(
        """
        UPDATE puzzle_attempts SET grade = CASE
            WHEN result <> 'correct' THEN 1
            WHEN time_taken_ms > 60000 THEN 2
            WHEN time_taken_ms < 10000 THEN 4
            ELSE 3 END
        """
    )
    op.alter_column("puzzle_attempts", "grade", nullable=False)
    op.create_check_constraint("puzzle_attempts_grade", "puzzle_attempts", "grade BETWEEN 1 AND 4")
    op.create_index("ix_puzzle_attempts_created_at", "puzzle_attempts", ["created_at"])

    op.create_table(
        "puzzle_srs",
        sa.Column(
            "puzzle_id",
            sa.Integer(),
            sa.ForeignKey("puzzles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("state", sa.SmallInteger(), nullable=False),
        sa.Column("stability", sa.Float(), nullable=True),
        sa.Column("difficulty", sa.Float(), nullable=True),
        sa.Column("due", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_review", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reps", sa.Integer(), nullable=False),
        sa.Column("lapses", sa.Integer(), nullable=False),
    )
    op.create_index("ix_puzzle_srs_user_due", "puzzle_srs", ["user_id", "due"])

    op.create_table(
        "training_settings",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("new_per_day", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.UniqueConstraint("user_id"),
        sa.CheckConstraint("new_per_day >= 0", name="training_settings_new_per_day"),
    )

    _rebuild_srs()


def _rebuild_srs() -> None:
    from app.srs import replay  # pure (fsrs only), safe to use from a migration

    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT puzzle_id, user_id, grade, created_at FROM puzzle_attempts"
            " ORDER BY puzzle_id, created_at, id"
        )
    ).all()
    by_puzzle: dict[int, tuple[int, list]] = {}
    for puzzle_id, user_id, grade, created_at in rows:
        by_puzzle.setdefault(puzzle_id, (user_id, []))[1].append((grade, created_at))
    for puzzle_id, (user_id, reviews) in by_puzzle.items():
        s = replay(reviews)
        assert s is not None
        conn.execute(
            sa.text(
                "INSERT INTO puzzle_srs (puzzle_id, user_id, state, stability, difficulty,"
                " due, last_review, reps, lapses) VALUES (:p, :u, :state, :stab, :diff,"
                " :due, :last, :reps, :lapses)"
            ),
            {
                "p": puzzle_id,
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
    op.drop_table("training_settings")
    op.drop_table("puzzle_srs")
    op.drop_index("ix_puzzle_attempts_created_at", table_name="puzzle_attempts")
    op.drop_constraint("puzzle_attempts_grade", "puzzle_attempts", type_="check")
    op.drop_column("puzzle_attempts", "grade")
