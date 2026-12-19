"""Trainer API: next-puzzle selection and attempt recording (Postgres; no engine)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app import detect
from app.models import DEFAULT_USER_ID, Puzzle, PuzzleAttempt, PuzzleSrs, TrainingSettings
from app.puzzles import detect_for_game
from app.srs import replay
from app.training import daily_session, record_attempt
from tests.conftest import make_client
from tests.detector_fixtures import quiet
from tests.test_puzzles import (  # noqa: F401  (fixtures)
    add_game,
    clean_db,
    distinct,
    factory,
    puzzles,
    set_analysis,
    two_puzzle_rows,
)


@pytest.fixture
def client(clean_db: Engine) -> TestClient:  # noqa: F811
    return make_client(clean_db)


def attempt(client: TestClient, puzzle_id: int, result: str = "correct", ms: int = 1000):
    return client.post(
        f"/api/puzzles/{puzzle_id}/attempts", json={"result": result, "time_taken_ms": ms}
    )


def next_puzzle(client: TestClient, exclude: int | None = None) -> dict | None:
    params = {"exclude": exclude} if exclude is not None else {}
    return client.get("/api/train/next", params=params).json()["puzzle"]


def test_next_puzzle_is_none_without_puzzles(client: TestClient) -> None:
    body = client.get("/api/train/next").json()
    assert (body["puzzle"], body["kind"]) == (None, None)
    assert body["progress"] == {
        "reviews_done": 0,
        "reviews_total": 0,
        "new_done": 0,
        "new_total": 0,
        "new_per_day": 10,
        "due_tomorrow": 0,
        "puzzles_total": 0,
        "learned": 0,
    }


def test_next_puzzle_serves_new_puzzles_by_severity_then_recency(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    old = add_game(factory, two_puzzle_rows(), ext="old00001", played_day=1)
    new = add_game(factory, distinct(two_puzzle_rows()[:12], "new"), ext="new00001", played_day=5)
    detect.run(factory)

    seen = []
    for _ in range(3):
        body = client.get("/api/train/next").json()
        assert body["kind"] == "new"
        p = body["puzzle"]
        seen.append((p["game_id"], p["ply"]))
        assert attempt(client, p["id"]).status_code == 201
    # Equal win% drops: most recent game first.
    assert seen == [(new, 11), (old, 11), (old, 15)]

    # All introduced and scheduled for later: today's session is done.
    body = client.get("/api/train/next").json()
    assert body["puzzle"] is None and body["kind"] is None
    progress = body["progress"]
    assert (progress["new_done"], progress["new_total"], progress["reviews_total"]) == (3, 3, 0)
    assert progress["puzzles_total"] == 3


def test_exclude_falls_back_to_the_only_puzzle(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    add_game(factory, two_puzzle_rows()[:12])
    detect.run(factory)
    only = next_puzzle(client)["id"]
    assert next_puzzle(client, exclude=only)["id"] == only


def test_next_puzzle_payload_has_game_info_and_pre_move_position(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    gid = add_game(factory, two_puzzle_rows())
    detect.run(factory)
    with factory() as session:
        first = puzzles(session, gid)[0]
    attempt(client, first.id)
    p = next_puzzle(client)
    assert (p["ply"], p["type"], p["fen"], p["prev_move_uci"]) == (
        15,
        "missed_opportunity",
        "fen-15",
        "g8f6",
    )
    assert p["prev_fen"] == "fen-14"  # analysis row of the opponent's previous ply
    assert p["lichess_url"] == "https://lichess.org/abcd1234#15"
    assert (p["opponent_name"], p["time_control"]) == ("them", "300+0")
    assert p["played_at"].startswith("2026-12-01")


def test_record_attempt(client: TestClient, factory: sessionmaker[Session]) -> None:  # noqa: F811
    add_game(factory, two_puzzle_rows()[:12])
    detect.run(factory)
    pid = next_puzzle(client)["id"]

    res = attempt(client, pid, "revealed", 4321)
    assert res.status_code == 201
    body = res.json()
    assert (body["puzzle_id"], body["result"], body["time_taken_ms"]) == (pid, "revealed", 4321)
    assert (body["grade"], body["interval_days"]) == ("again", 1)
    with factory() as session:
        row = session.scalars(select(PuzzleAttempt)).one()
        srs = session.get_one(PuzzleSrs, pid)
    assert (row.user_id, row.puzzle_id, row.result, row.grade) == (
        DEFAULT_USER_ID,
        pid,
        "revealed",
        1,
    )
    assert srs.due == datetime.fromisoformat(body["next_due"]) == row.created_at + timedelta(1)
    assert (srs.reps, srs.lapses) == (1, 0)

    res = client.post(
        f"/api/puzzles/{pid}/attempts",
        json={"result": "correct", "time_taken_ms": 2000, "had_alternative": True},
    )
    assert res.json()["grade"] == "hard"
    assert attempt(client, pid, "correct", 2000).json()["grade"] == "easy"
    assert attempt(client, pid, "correct", 20_000).json()["grade"] == "good"
    assert row.created_at is not None

    assert attempt(client, pid + 999).status_code == 404
    assert attempt(client, pid, "great").status_code == 422
    assert attempt(client, pid, "correct", -1).status_code == 422


def test_attempts_are_deleted_with_their_puzzle(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    gid = add_game(factory, two_puzzle_rows())
    detect.run(factory)
    with factory() as session:
        dropped, kept = puzzles(session, gid)
    attempt(client, dropped.id)
    attempt(client, kept.id)

    rows = two_puzzle_rows()
    rows[10] = quiet(11, 60)  # a re-run no longer finds the ply-11 puzzle
    with factory() as session:
        set_analysis(session, gid, rows)
        detect_for_game(session, gid)
        session.commit()
        remaining = session.scalars(select(PuzzleAttempt.puzzle_id)).all()
    assert remaining == [kept.id]


def test_daily_session_scopes_to_user(factory: sessionmaker[Session]) -> None:  # noqa: F811
    add_game(factory, two_puzzle_rows()[:12])
    detect.run(factory)
    with factory() as session:
        assert daily_session(session, DEFAULT_USER_ID, NOW).puzzle is not None
        assert daily_session(session, DEFAULT_USER_ID + 1, NOW).puzzle is None
        assert session.scalar(select(func.count()).select_from(PuzzleAttempt)) == 0


# --- Daily session composition (deterministic times) ---------------------------------

# 2026-07-01 12:00 in London (BST, UTC+1).
NOW = datetime(2026, 7, 1, 11, 0, tzinfo=UTC)


def make_puzzles(f: sessionmaker[Session], specs: list[tuple[float, int]]) -> list[int]:
    """One puzzle per (win% drop, game day); returns their ids in spec order."""
    ids = []
    for i, (drop, day) in enumerate(specs):
        gid = add_game(f, [quiet(1)], ext=f"g{i:07d}", played_day=day)
        with f() as session:
            p = Puzzle(
                user_id=DEFAULT_USER_ID,
                game_id=gid,
                ply=1,
                type="blunder",
                fen=f"fen-{i}",
                dedup_key=f"fen-{i}|e2e4",
                my_color="white",
                best_move_uci="e2e4",
                best_move_san="e4",
                best_line=["e2e4"],
                played_move_uci="a2a3",
                played_move_san="a3",
                win_before=80.0,
                win_after_played=80.0 - drop,
                win_after_best=80.0,
                prev_move_uci=None,
                detector_version=1,
            )
            session.add(p)
            session.commit()
            ids.append(p.id)
    return ids


def solve(f: sessionmaker[Session], pid: int, at: datetime, result: str = "correct") -> None:
    with f() as session:
        record_attempt(session, session.get_one(Puzzle, pid), result, 20_000, now=at)
        session.commit()


def pick(f: sessionmaker[Session], at: datetime, exclude: int | None = None):
    with f() as session:
        return daily_session(session, DEFAULT_USER_ID, at, exclude)


def set_new_per_day(f: sessionmaker[Session], n: int, tz: str = "Europe/London") -> None:
    with f() as session:
        session.add(TrainingSettings(user_id=DEFAULT_USER_ID, new_per_day=n, timezone=tz))
        session.commit()


def test_new_puzzles_ordered_by_severity_then_recency(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    mild_new, big_old, big_new, mid = make_puzzles(factory, [(10, 20), (40, 1), (40, 15), (25, 28)])
    order = []
    for _ in range(4):
        sel = pick(factory, NOW)
        assert sel.kind == "new"
        order.append(sel.puzzle.id)
        solve(factory, sel.puzzle.id, NOW)
    assert order == [big_new, big_old, mid, mild_new]


def test_new_puzzle_cap_per_local_day(factory: sessionmaker[Session]) -> None:  # noqa: F811
    set_new_per_day(factory, 2)
    ids = make_puzzles(factory, [(50 - i, 1) for i in range(5)])
    sel = pick(factory, NOW)
    assert (sel.progress.new_done, sel.progress.new_total, sel.progress.new_per_day) == (0, 2, 2)
    solve(factory, ids[0], NOW)
    solve(factory, ids[1], NOW + timedelta(minutes=1))
    sel = pick(factory, NOW + timedelta(minutes=2))
    assert sel.puzzle is None
    assert (sel.progress.new_done, sel.progress.new_total) == (2, 2)
    # Still "today" at 23:30 London (22:30 UTC); a new day starts at London midnight.
    assert pick(factory, datetime(2026, 7, 1, 22, 30, tzinfo=UTC)).puzzle is None
    sel = pick(factory, datetime(2026, 7, 1, 23, 0, tzinfo=UTC))
    assert (sel.kind, sel.puzzle.id) == ("new", ids[2])
    assert (sel.progress.new_done, sel.progress.new_total) == (0, 2)


def test_day_boundary_follows_the_configured_timezone(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    set_new_per_day(factory, 1, tz="America/New_York")
    a, b = make_puzzles(factory, [(50, 1), (40, 1)])
    solve(factory, a, datetime(2026, 7, 1, 3, 0, tzinfo=UTC))  # 23:00 on 30 June in New York
    # 03:30 UTC is still 30 June in New York: cap reached.
    assert pick(factory, datetime(2026, 7, 1, 3, 30, tzinfo=UTC)).puzzle is None
    # 04:00 UTC = midnight in New York: a new day.
    assert pick(factory, datetime(2026, 7, 1, 4, 0, tzinfo=UTC)).puzzle.id == b


def test_due_reviews_come_first_most_overdue_first(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    r1, r2, n1 = make_puzzles(factory, [(5, 1), (5, 2), (60, 3)])
    solve(factory, r1, NOW - timedelta(days=10), "failed")  # due 9 days ago
    solve(factory, r2, NOW - timedelta(days=3), "failed")  # due 2 days ago
    sel = pick(factory, NOW)
    assert (sel.kind, sel.puzzle.id) == ("review", r1)
    assert (sel.progress.reviews_done, sel.progress.reviews_total) == (0, 2)
    solve(factory, r1, NOW)
    sel = pick(factory, NOW)
    assert (sel.kind, sel.puzzle.id) == ("review", r2)
    assert (sel.progress.reviews_done, sel.progress.reviews_total) == (1, 2)
    solve(factory, r2, NOW)
    sel = pick(factory, NOW)
    assert (sel.kind, sel.puzzle.id) == ("new", n1)  # despite being the most severe
    assert (sel.progress.reviews_done, sel.progress.reviews_total) == (2, 2)


def test_reviews_due_later_today_are_included_and_tomorrow_is_counted(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    set_new_per_day(factory, 0)
    today, tomorrow, later = make_puzzles(factory, [(5, 1), (5, 2), (5, 3)])
    # Failed puzzles come back after exactly one day.
    solve(factory, today, datetime(2026, 6, 30, 20, 0, tzinfo=UTC), "failed")  # due 21:00 today
    solve(factory, tomorrow, datetime(2026, 7, 1, 10, 0, tzinfo=UTC), "failed")
    solve(factory, later, datetime(2026, 7, 1, 10, 0, tzinfo=UTC))  # Good: several days
    sel = pick(factory, NOW)
    assert (sel.kind, sel.puzzle.id) == ("review", today)
    assert (sel.progress.reviews_done, sel.progress.reviews_total) == (0, 1)
    # Due by the end of tomorrow: `today` (if left undone) and `tomorrow`, not `later`.
    assert sel.progress.due_tomorrow == 2
    solve(factory, today, NOW, "failed")  # back tomorrow
    sel = pick(factory, NOW)
    assert sel.puzzle is None
    assert (sel.progress.reviews_done, sel.progress.reviews_total) == (1, 1)
    assert sel.progress.due_tomorrow == 2


def test_exclude_skips_the_puzzle_just_shown(factory: sessionmaker[Session]) -> None:  # noqa: F811
    a, b = make_puzzles(factory, [(50, 1), (40, 1)])
    assert pick(factory, NOW, exclude=a).puzzle.id == b
    assert pick(factory, NOW, exclude=b).puzzle.id == a


def test_scheduling_is_reproducible_from_attempts(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    (pid,) = make_puzzles(factory, [(30, 1)])
    at = NOW
    for result in ["correct", "correct", "failed", "correct"]:
        solve(factory, pid, at, result)
        with factory() as session:
            at = session.get_one(PuzzleSrs, pid).due
    with factory() as session:
        stored = session.get_one(PuzzleSrs, pid)
        attempts = session.scalars(
            select(PuzzleAttempt).where(PuzzleAttempt.puzzle_id == pid).order_by(PuzzleAttempt.id)
        ).all()
        rebuilt = replay((a.grade, a.created_at) for a in attempts)
    assert rebuilt is not None
    assert (rebuilt.due, rebuilt.stability, rebuilt.reps, rebuilt.lapses) == (
        stored.due,
        stored.stability,
        4,
        1,
    )


def test_training_settings_api(client: TestClient) -> None:
    assert client.get("/api/settings/training").json() == {
        "new_per_day": 10,
        "timezone": "Europe/London",
        "retire_after_days": 120,
    }
    body = {"new_per_day": 3, "timezone": "America/New_York", "retire_after_days": 90}
    assert client.put("/api/settings/training", json=body).json() == body
    assert client.get("/api/settings/training").json() == body
    assert client.get("/api/train/next").json()["progress"]["new_per_day"] == 3
    bad = {"new_per_day": 3, "timezone": "Mars/Olympus"}
    assert client.put("/api/settings/training", json=bad).status_code == 422
    assert client.put("/api/settings/training", json=body | {"new_per_day": -1}).status_code == 422
    assert (
        client.put("/api/settings/training", json=body | {"retire_after_days": 0}).status_code
        == 422
    )
    # Older clients that don't send the threshold get the default.
    legacy = {"new_per_day": 3, "timezone": "America/New_York"}
    assert client.put("/api/settings/training", json=legacy).json()["retire_after_days"] == 120
