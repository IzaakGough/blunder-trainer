from alembic import command
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.orm import Session

from app.models import DEFAULT_USER_ID, PuzzleAttempt, PuzzleSrs, User
from app.srs import Grade, replay
from tests.conftest import alembic_config


def test_baseline_seeds_single_user(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        users = session.scalars(select(User)).all()
    assert [(u.id, u.username) for u in users] == [(DEFAULT_USER_ID, "owner")]


def test_migrations_round_trip(db_url: str, db_engine: Engine) -> None:
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "base")
    assert "users" not in inspect(db_engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "users" in inspect(db_engine).get_table_names()


def test_srs_migration_grades_and_schedules_existing_attempts(
    db_url: str, db_engine: Engine
) -> None:
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0005")
    try:
        with db_engine.begin() as conn:
            conn.execute(text("TRUNCATE games CASCADE"))
            gid = conn.execute(
                text(
                    "INSERT INTO games (user_id, source, external_id, url, played_at, variant,"
                    " speed, rated, time_control, my_color, my_name, opponent_name, result,"
                    " outcome, pgn, clocks) VALUES (1, 'lichess', 'mig00001', 'u', now(),"
                    " 'standard', 'blitz', true, '300+0', 'white', 'me', 'them', '1-0', 'win',"
                    " '', '{}') RETURNING id"
                )
            ).scalar_one()
            pid = conn.execute(
                text(
                    "INSERT INTO puzzles (user_id, game_id, ply, type, fen, my_color,"
                    " best_move_uci, best_move_san, best_line, played_move_uci, played_move_san,"
                    " win_before, win_after_played, win_after_best, detector_version)"
                    " VALUES (1, :g, 1, 'blunder', 'f', 'white', 'e2e4', 'e4', '[]', 'a2a3',"
                    " 'a3', 80, 40, 80, 1) RETURNING id"
                ),
                {"g": gid},
            ).scalar_one()
            for result, ms, at in [
                ("correct", 5_000, "2026-01-01T10:00Z"),
                ("revealed", 5_000, "2026-01-05T10:00Z"),
                ("correct", 90_000, "2026-01-06T10:00Z"),
                ("correct", 30_000, "2026-01-08T10:00Z"),
            ]:
                conn.execute(
                    text(
                        "INSERT INTO puzzle_attempts (user_id, puzzle_id, result, time_taken_ms,"
                        " created_at) VALUES (1, :p, :r, :ms, :at)"
                    ),
                    {"p": pid, "r": result, "ms": ms, "at": at},
                )
        command.upgrade(cfg, "head")
        with Session(db_engine) as session:
            grades = session.scalars(
                select(PuzzleAttempt.grade).order_by(PuzzleAttempt.created_at)
            ).all()
            srs = session.get_one(PuzzleSrs, pid)
            attempts = session.scalars(select(PuzzleAttempt).order_by(PuzzleAttempt.id)).all()
        assert grades == [Grade.EASY, Grade.AGAIN, Grade.HARD, Grade.GOOD]
        expected = replay((a.grade, a.created_at) for a in attempts)
        assert expected is not None
        assert (srs.due, srs.reps, srs.lapses) == (expected.due, 4, 1)
    finally:
        command.upgrade(cfg, "head")
        with db_engine.begin() as conn:
            conn.execute(text("TRUNCATE games CASCADE"))
