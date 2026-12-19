from alembic import command
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.orm import Session

from app.models import DEFAULT_USER_ID, Puzzle, PuzzleAttempt, PuzzleOccurrence, PuzzleSrs, User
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


def test_dedup_migration_collapses_duplicates(db_url: str, db_engine: Engine) -> None:
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - {} {}"
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0008")
    try:
        with db_engine.begin() as conn:
            conn.execute(text("TRUNCATE games CASCADE"))

            def game(ext: str, played: str) -> int:
                return conn.execute(
                    text(
                        "INSERT INTO games (user_id, source, external_id, url, played_at,"
                        " variant, speed, rated, time_control, my_color, my_name, opponent_name,"
                        " result, outcome, pgn, clocks) VALUES (1, 'lichess', :e, 'u', :p,"
                        " 'standard', 'blitz', true, '300+0', 'white', 'me', 'them', '1-0',"
                        " 'win', '', '{}') RETURNING id"
                    ),
                    {"e": ext, "p": played},
                ).scalar_one()

            def puzzle(gid: int, f: str, played: str, best: str = "f1c4", **kw) -> int:
                return conn.execute(
                    text(
                        "INSERT INTO puzzles (user_id, game_id, ply, type, fen, my_color,"
                        " best_move_uci, best_move_san, best_line, played_move_uci,"
                        " played_move_san, win_before, win_after_played, win_after_best,"
                        " detector_version, line, line_version, reported_at, report_reason)"
                        " VALUES (1, :g, :ply, 'blunder', :f, 'white', :b, 'Bc4', '[]', :pl,"
                        " :pl, 80, 40, 80, 1, CAST(:line AS jsonb), :lv, :ra, :rr) RETURNING id"
                    ),
                    {"g": gid, "f": f, "b": best, "pl": played}
                    | {"line": None, "lv": None, "ra": None, "rr": None, "ply": 11}
                    | kw,
                ).scalar_one()

            g1 = game("mig00001", "2026-01-01T10:00Z")
            g2 = game("mig00002", "2026-01-03T10:00Z")
            line = '[{"uci": "f1c4", "san": "Bc4", "alternatives": []}]'
            a = puzzle(g1, fen.format(2, 3), "a2a3", line=line, lv=1)
            b = puzzle(g2, fen.format(6, 9), "b2b3", ra="2026-01-04T10:00Z", rr="bad")
            c = puzzle(g2, fen.format(2, 3), "a2a3", best="d2d4", ply=13)
            for pid, at, result in [
                (a, "2026-01-02T10:00Z", "correct"),
                (b, "2026-01-05T10:00Z", "failed"),
                (a, "2026-01-06T10:00Z", "correct"),
            ]:
                conn.execute(
                    text(
                        "INSERT INTO puzzle_attempts (user_id, puzzle_id, result, time_taken_ms,"
                        " grade, created_at) VALUES (1, :p, :r, 20000, :g, :at)"
                    ),
                    {"p": pid, "r": result, "g": 3 if result == "correct" else 1, "at": at},
                )
            for pid in (a, b):
                conn.execute(
                    text(
                        "INSERT INTO puzzle_srs (puzzle_id, user_id, state, due, reps, lapses)"
                        " VALUES (:p, 1, 2, now(), 1, 0)"
                    ),
                    {"p": pid},
                )
        command.upgrade(cfg, "head")
        with Session(db_engine) as session:
            puzzles = session.scalars(select(Puzzle).order_by(Puzzle.id)).all()
            assert [p.id for p in puzzles] == [a, c]
            kept = puzzles[0]
            # Display data from the most recent game; line and report kept from the group.
            assert (kept.game_id, kept.played_move_uci, kept.fen) == (g2, "b2b3", fen.format(6, 9))
            assert kept.line_version == 1 and kept.line[0]["uci"] == "f1c4"
            assert kept.report_reason == "bad" and kept.reported_at is not None
            assert kept.dedup_key == f"{fen.format(2, 3).rsplit(' ', 2)[0]}|f1c4"
            occ = session.scalars(
                select(PuzzleOccurrence)
                .where(PuzzleOccurrence.puzzle_id == a)
                .order_by(PuzzleOccurrence.game_id)
            ).all()
            assert [(o.game_id, o.played_move_uci, o.caused_lapse) for o in occ] == [
                (g1, "a2a3", False),
                (g2, "b2b3", False),
            ]
            attempts = session.scalars(
                select(PuzzleAttempt).order_by(PuzzleAttempt.created_at)
            ).all()
            assert {at.puzzle_id for at in attempts} == {a}
            srs = session.get_one(PuzzleSrs, a)
            expected = replay((at.grade, at.created_at) for at in attempts)
            assert expected is not None
            assert (srs.due, srs.stability, srs.reps, srs.lapses) == (
                expected.due,
                expected.stability,
                3,
                1,
            )
            assert session.get(PuzzleSrs, c) is None
    finally:
        command.upgrade(cfg, "head")
        with db_engine.begin() as conn:
            conn.execute(text("TRUNCATE games CASCADE"))
