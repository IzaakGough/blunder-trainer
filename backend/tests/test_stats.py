"""Stats page aggregations (Postgres; no engine)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert
from sqlalchemy.orm import Session, sessionmaker

from app.detector import DEFAULT_CONFIG, Ply, is_blunder
from app.models import (
    DEFAULT_USER_ID,
    AnalysisJob,
    Game,
    PlyAnalysis,
    Puzzle,
    PuzzleAttempt,
    PuzzleOccurrence,
    PuzzleSrs,
    TrainingSettings,
)
from app.stats import compute_stats, game_phase, streak_days, week_start
from tests.conftest import make_client
from tests.detector_fixtures import quiet, row
from tests.test_puzzles import clean_db, factory  # noqa: F401  (fixtures)

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
NO_QUEENS = "rnb1kbnr/pppppppp/8/8/8/8/PPPPPPPP/RNB1KBNR w KQkq - 0 1"
QUEENS_AND_BISHOPS = "4kb2/3q4/8/8/8/8/3Q4/2B1K3 w - - 0 1"  # Q+B each: 24 points
NOW = datetime(2026, 12, 16, 12, tzinfo=UTC)  # a Wednesday


@pytest.fixture
def client(clean_db: Engine) -> TestClient:  # noqa: F811
    return make_client(clean_db)


def blunder(ply: int, fen: str = START) -> dict:
    return row(ply, 60, 30) | {"fen_before": fen}


def add_game(
    factory: sessionmaker[Session],  # noqa: F811
    rows: list[dict],
    played_at: datetime,
    *,
    ext: str,
    speed: str = "blitz",
    color: str = "white",
    status: str | None = "done",
) -> int:
    with factory() as session:
        game = Game(
            user_id=DEFAULT_USER_ID,
            source="lichess",
            external_id=ext,
            url=f"https://lichess.org/{ext}",
            played_at=played_at,
            variant="standard",
            speed=speed,
            rated=True,
            time_control="300+0",
            base_seconds=300,
            increment_seconds=0,
            my_color=color,
            my_name="me",
            opponent_name="them",
            result="1-0",
            outcome="win",
            pgn="",
            clocks=[],
        )
        session.add(game)
        session.flush()
        if rows:
            session.execute(insert(PlyAnalysis), [r | {"game_id": game.id} for r in rows])
        if status is not None:
            session.add(AnalysisJob(user_id=DEFAULT_USER_ID, game_id=game.id, status=status))
        session.commit()
        return game.id


def add_puzzle(
    factory: sessionmaker[Session],  # noqa: F811
    game_id: int,
    ply: int,
    *,
    reported: bool = False,
    interval_days: float | None = None,
    due: datetime | None = None,
) -> int:
    with factory() as session:
        p = Puzzle(
            user_id=DEFAULT_USER_ID,
            game_id=game_id,
            ply=ply,
            type="blunder",
            fen=f"fen-{ply}",
            my_color="white",
            best_move_uci="e2e4",
            best_move_san="e4",
            best_line=["e2e4"],
            played_move_uci="a2a3",
            played_move_san="a3",
            win_before=60,
            win_after_played=30,
            win_after_best=60,
            detector_version=1,
            dedup_key=f"k-{game_id}-{ply}",
            reported_at=NOW if reported else None,
        )
        session.add(p)
        session.flush()
        if interval_days is not None or due is not None:
            last = NOW - timedelta(days=1)
            session.add(
                PuzzleSrs(
                    puzzle_id=p.id,
                    user_id=DEFAULT_USER_ID,
                    state=2,
                    due=due or last + timedelta(days=interval_days or 0),
                    last_review=last,
                    reps=1,
                    lapses=0,
                )
            )
        session.commit()
        return p.id


def add_attempt(
    factory: sessionmaker[Session],  # noqa: F811
    puzzle_id: int,
    at: datetime,
    result: str = "correct",
    mode: str = "session",
) -> None:
    with factory() as session:
        session.add(
            PuzzleAttempt(
                user_id=DEFAULT_USER_ID,
                puzzle_id=puzzle_id,
                result=result,
                mode=mode,
                time_taken_ms=1000,
                grade=3 if result == "correct" else 1,
                created_at=at,
            )
        )
        session.commit()


def add_occurrence(
    factory: sessionmaker[Session],  # noqa: F811
    puzzle_id: int,
    game_id: int,
    *,
    lapse: bool = True,
    ply: int = 11,
) -> None:
    with factory() as session:
        session.add(
            PuzzleOccurrence(
                user_id=DEFAULT_USER_ID,
                puzzle_id=puzzle_id,
                game_id=game_id,
                ply=ply,
                played_move_uci="a2a3",
                played_move_san="a3",
                win_before=60,
                win_after_played=30,
                win_after_best=60,
                caused_lapse=lapse,
            )
        )
        session.commit()


def set_timezone(factory: sessionmaker[Session], tz: str) -> None:  # noqa: F811
    with factory() as session:
        session.add(TrainingSettings(user_id=DEFAULT_USER_ID, new_per_day=10, timezone=tz))
        session.commit()


def stats(factory: sessionmaker[Session]):  # noqa: F811
    with factory() as session:
        return compute_stats(session, DEFAULT_USER_ID, NOW)


# --- pure helpers -----------------------------------------------------------------------


def test_game_phase() -> None:
    assert game_phase(20, NO_QUEENS) == "opening"  # ply <= 20 wins over material
    assert game_phase(21, START) == "middlegame"
    assert game_phase(21, NO_QUEENS) == "endgame"  # queens off
    assert game_phase(40, QUEENS_AND_BISHOPS) == "endgame"  # <= 26 points of pieces
    assert game_phase(40, "fen-40") == "middlegame"  # not a FEN: no material judgement


def test_blunder_uses_the_detector_threshold() -> None:
    t = DEFAULT_CONFIG.min_drop
    assert is_blunder(Ply.from_row(row(11, 60, 60 - t - 1)))
    assert not is_blunder(Ply.from_row(row(11, 60, 60 - t + 1)))
    assert not is_blunder(Ply.from_row(quiet(11)))  # played the best move
    assert not is_blunder(Ply.from_row(row(11, 60, 30) | {"lines": []}))  # no engine lines


def test_week_start_is_local_monday() -> None:
    sunday_night = datetime(2026, 12, 13, 23, 30, tzinfo=UTC)
    assert week_start(sunday_night, ZoneInfo("Europe/London")) == date(2026, 12, 7)
    assert week_start(sunday_night, ZoneInfo("Asia/Tokyo")) == date(2026, 12, 14)


def test_streak_days() -> None:
    today = date(2026, 12, 16)
    days = {today - timedelta(days=n) for n in (1, 2, 3, 5)}
    assert streak_days(days, today) == 3  # not yet today: counts to yesterday
    assert streak_days(days | {today}, today) == 4
    assert streak_days({today - timedelta(days=2)}, today) == 0
    assert streak_days(set(), today) == 0


# --- game stats -------------------------------------------------------------------------


def test_empty(factory: sessionmaker[Session]) -> None:  # noqa: F811
    s = stats(factory)
    assert s.games.games_analysed == 0
    assert (s.games.weekly, s.games.by_phase, s.games.by_speed, s.games.by_color) == (
        [],
        [],
        [],
        [],
    )
    assert s.repeat_mistakes == []
    p = s.practice
    assert (p.solved, p.attempts, p.accuracy, p.streak_days, p.reviews_due) == (0, 0, None, 0, 0)
    assert (p.learned, p.puzzles_total) == (0, 0)


def test_counts_only_my_blunders_in_analysed_games(factory: sessionmaker[Session]) -> None:  # noqa: F811
    t = DEFAULT_CONFIG.min_drop
    rows = [quiet(n) for n in range(1, 11)]
    rows += [blunder(11), blunder(12), row(13, 60, 60 - t + 1), blunder(15)]  # 12: opponent
    add_game(factory, rows, datetime(2026, 12, 1, tzinfo=UTC), ext="g1")
    add_game(factory, [blunder(11)], datetime(2026, 12, 1, tzinfo=UTC), ext="g2", status="pending")
    add_game(factory, [blunder(11)], datetime(2026, 12, 1, tzinfo=UTC), ext="g3", status="failed")
    add_game(factory, [blunder(11)], datetime(2026, 12, 1, tzinfo=UTC), ext="g4", status=None)
    g = stats(factory).games
    assert (g.games_analysed, g.blunders, g.blunder_threshold) == (1, 2, t)


def test_weekly_buckets_in_local_timezone(factory: sessionmaker[Session]) -> None:  # noqa: F811
    set_timezone(factory, "Asia/Tokyo")
    sunday_night = datetime(2026, 12, 13, 23, 30, tzinfo=UTC)  # Monday morning in Tokyo
    add_game(factory, [blunder(21), blunder(23)], datetime(2026, 11, 24, tzinfo=UTC), ext="a")
    add_game(factory, [blunder(21)], sunday_night, ext="b")
    add_game(factory, [quiet(21)], datetime(2026, 12, 15, tzinfo=UTC), ext="c")
    weekly = [(w, r.games, r.blunders, r.per_game) for w, r in stats(factory).games.weekly]
    assert weekly == [
        (date(2026, 11, 23), 1, 2, 2.0),
        (date(2026, 11, 30), 0, 0, None),  # empty weeks are kept (gaps), not dropped
        (date(2026, 12, 7), 0, 0, None),
        (date(2026, 12, 14), 2, 1, 0.5),
    ]


def test_breakdowns(factory: sessionmaker[Session]) -> None:  # noqa: F811
    day = datetime(2026, 12, 1, tzinfo=UTC)
    # Game 1 (blitz, white): opening + middlegame + endgame blunder.
    add_game(
        factory,
        [blunder(11), blunder(21), blunder(31, NO_QUEENS)],
        day,
        ext="w1",
    )
    # Game 2 (rapid, black): one middlegame blunder (black plies are even).
    add_game(
        factory,
        [blunder(22) | {"color": "black"}],
        day,
        ext="b1",
        speed="rapid",
        color="black",
    )
    # Game 3 (classical, black): clean.
    add_game(factory, [quiet(22)], day, ext="b2", speed="classical", color="black")
    g = stats(factory).games
    as_tuples = lambda rates: [(r.key, r.games, r.blunders) for r in rates]  # noqa: E731
    assert as_tuples(g.by_phase) == [
        ("opening", 3, 1),
        ("middlegame", 3, 2),
        ("endgame", 3, 1),
    ]
    assert as_tuples(g.by_speed) == [("blitz", 1, 3), ("rapid", 1, 1), ("classical", 1, 0)]
    assert as_tuples(g.by_color) == [("white", 1, 3), ("black", 2, 1)]
    assert [r.per_game for r in g.by_color] == [3.0, 0.5]


# --- practice stats ---------------------------------------------------------------------


def test_practice_stats(factory: sessionmaker[Session]) -> None:  # noqa: F811
    gid = add_game(factory, [], datetime(2026, 12, 1, tzinfo=UTC), ext="g")
    learned = add_puzzle(factory, gid, 11, interval_days=150)
    due = add_puzzle(factory, gid, 13, due=NOW + timedelta(hours=2))  # due later today
    add_puzzle(factory, gid, 15, interval_days=30)  # neither
    add_puzzle(factory, gid, 17)  # new
    reported = add_puzzle(factory, gid, 19, reported=True, interval_days=200, due=NOW)
    yesterday, two_days_ago = NOW - timedelta(days=1), NOW - timedelta(days=2)
    add_attempt(factory, learned, two_days_ago, "failed")
    add_attempt(factory, learned, yesterday)
    add_attempt(factory, due, yesterday)
    add_attempt(factory, due, NOW, "revealed")
    add_attempt(factory, due, NOW, mode="practice")  # free practice counts too
    add_attempt(factory, reported, NOW - timedelta(days=3))  # streak only
    p = stats(factory).practice
    assert (p.attempts, p.correct, p.solved) == (5, 3, 2)
    assert p.accuracy == 0.6
    assert p.streak_days == 4
    assert (p.reviews_due, p.learned, p.puzzles_total) == (1, 1, 4)


def test_repeat_mistakes_per_week_since_training_began(factory: sessionmaker[Session]) -> None:  # noqa: F811
    g_before = add_game(factory, [], datetime(2026, 11, 20, tzinfo=UTC), ext="g0")
    g1 = add_game(factory, [], datetime(2026, 12, 2, tzinfo=UTC), ext="g1")
    g2 = add_game(factory, [], datetime(2026, 12, 3, tzinfo=UTC), ext="g2")
    pid = add_puzzle(factory, g_before, 11)
    bad = add_puzzle(factory, g_before, 13, reported=True)
    add_attempt(factory, pid, datetime(2026, 11, 25, tzinfo=UTC))
    add_occurrence(factory, pid, g_before, lapse=False)  # the original mistake
    add_occurrence(factory, pid, g1)
    add_occurrence(factory, pid, g2)
    add_occurrence(factory, bad, g1, ply=13)  # reported puzzle: excluded
    weeks = [(w.week_start, w.count) for w in stats(factory).repeat_mistakes]
    assert weeks == [
        (date(2026, 11, 23), 0),
        (date(2026, 11, 30), 2),
        (date(2026, 12, 7), 0),
        (date(2026, 12, 14), 0),  # up to this week
    ]


def test_stats_api(client: TestClient, factory: sessionmaker[Session]) -> None:  # noqa: F811
    body = client.get("/api/stats").json()
    assert body["timezone"] == "Europe/London"
    assert body["practice"]["accuracy"] is None
    assert body["games"]["weekly"] == []
    add_game(factory, [blunder(21)], datetime(2026, 12, 1, tzinfo=UTC), ext="g1")
    body = client.get("/api/stats").json()
    assert body["games"]["weekly"] == [
        {
            "key": "2026-11-30",
            "week_start": "2026-11-30",
            "games": 1,
            "blunders": 1,
            "per_game": 1.0,
        }
    ]
    assert body["games"]["by_phase"][1] == {
        "key": "middlegame",
        "games": 1,
        "blunders": 1,
        "per_game": 1.0,
    }
