"""Free practice (#10): attempts that don't touch the schedule, weighted selection, and
retirement of learned puzzles."""

from __future__ import annotations

import random
from collections import Counter
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import DEFAULT_USER_ID, Puzzle, PuzzleAttempt, PuzzleSrs, TrainingSettings
from app.srs import interval_days
from app.training import (
    PracticeCandidate,
    learned_puzzles,
    pick_practice,
    practice_candidates,
    practice_puzzle,
    practice_weight,
    rebuild_srs,
    record_attempt,
)
from tests.conftest import make_client
from tests.test_puzzles import clean_db, factory  # noqa: F401  (fixtures)
from tests.test_training import NOW, make_puzzles, pick, set_new_per_day, solve


@pytest.fixture
def client(clean_db: Engine) -> TestClient:  # noqa: F811
    return make_client(clean_db)


def practise(f: sessionmaker[Session], pid: int, at, result: str = "correct") -> None:
    with f() as session:
        record_attempt(
            session, session.get_one(Puzzle, pid), result, 20_000, mode="practice", now=at
        )
        session.commit()


def srs_row(f: sessionmaker[Session], pid: int) -> tuple | None:
    with f() as session:
        r = session.get(PuzzleSrs, pid)
        return r and (r.state, r.stability, r.difficulty, r.due, r.last_review, r.reps, r.lapses)


def retire(f: sessionmaker[Session], pid: int, days: float) -> None:
    """Give a puzzle a schedule with an interval of `days`."""
    with f() as session:
        row = session.get(PuzzleSrs, pid)
        if row is None:
            row = PuzzleSrs(puzzle_id=pid, user_id=DEFAULT_USER_ID, state=2, reps=5, lapses=0)
            session.add(row)
        row.last_review = NOW - timedelta(days=1)
        row.due = row.last_review + timedelta(days=days)
        session.commit()


# --- Practice attempts don't touch the schedule -----------------------------------------


def test_practice_attempt_leaves_srs_alone(factory: sessionmaker[Session]) -> None:  # noqa: F811
    (pid,) = make_puzzles(factory, [(30, 1)])
    solve(factory, pid, NOW - timedelta(days=5))
    before = srs_row(factory, pid)
    practise(factory, pid, NOW, "failed")
    practise(factory, pid, NOW + timedelta(minutes=1), "correct")
    assert srs_row(factory, pid) == before
    with factory() as session:
        modes = session.scalars(select(PuzzleAttempt.mode).order_by(PuzzleAttempt.id)).all()
        grades = session.scalars(select(PuzzleAttempt.grade).order_by(PuzzleAttempt.id)).all()
    assert modes == ["session", "practice", "practice"]
    assert grades[1] == 1  # still graded (for stats)


def test_practising_a_new_puzzle_does_not_introduce_it(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    set_new_per_day(factory, 1)
    a, b = make_puzzles(factory, [(50, 1), (40, 1)])
    practise(factory, a, NOW - timedelta(hours=1))
    assert srs_row(factory, a) is None
    sel = pick(factory, NOW)
    # `a` is still new (highest severity), nothing introduced today.
    assert (sel.kind, sel.puzzle.id) == ("new", a)
    assert (sel.progress.new_done, sel.progress.new_total) == (0, 1)
    solve(factory, a, NOW)
    sel = pick(factory, NOW)
    assert sel.puzzle is None
    assert (sel.progress.new_done, sel.progress.new_total) == (1, 1)
    del b


def test_practice_on_a_review_is_not_a_review_done(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    set_new_per_day(factory, 0)
    (pid,) = make_puzzles(factory, [(30, 1)])
    solve(factory, pid, NOW - timedelta(days=3), "failed")  # due 2 days ago
    practise(factory, pid, NOW - timedelta(minutes=5))
    sel = pick(factory, NOW)
    assert (sel.kind, sel.puzzle.id) == ("review", pid)
    assert (sel.progress.reviews_done, sel.progress.reviews_total) == (0, 1)


def test_replay_ignores_practice_attempts(factory: sessionmaker[Session]) -> None:  # noqa: F811
    (pid,) = make_puzzles(factory, [(30, 1)])
    at = NOW
    for result in ["correct", "failed", "correct"]:
        solve(factory, pid, at, result)
        practise(factory, pid, at + timedelta(hours=1), "failed")
        with factory() as session:
            at = session.get_one(PuzzleSrs, pid).due
    with factory() as session:
        rebuilt = rebuild_srs(session, pid)
    stored = srs_row(factory, pid)
    assert rebuilt is not None and stored is not None
    assert (rebuilt.due, rebuilt.stability, rebuilt.reps, rebuilt.lapses) == (
        stored[3],
        stored[1],
        3,
        1,
    )


# --- Practice selection -------------------------------------------------------------------


def test_practice_weight_prefers_weak_puzzles() -> None:
    fresh = PracticeCandidate(1, attempted=False, lapses=0, recent_fails=0)
    seen = PracticeCandidate(2, attempted=True, lapses=0, recent_fails=0)
    lapsed = PracticeCandidate(3, attempted=True, lapses=2, recent_fails=0)
    failing = PracticeCandidate(4, attempted=True, lapses=2, recent_fails=2)
    weights = [practice_weight(c) for c in (fresh, seen, lapsed, failing)]
    assert weights == sorted(weights) and len(set(weights)) == 4
    assert practice_weight(fresh) > 0
    # Capped: a pathological puzzle doesn't crowd out everything else.
    assert practice_weight(PracticeCandidate(5, True, 100, 100)) == practice_weight(
        PracticeCandidate(5, True, 5, 3)
    )


def test_pick_practice_never_repeats_and_is_weighted() -> None:
    weak = PracticeCandidate(1, attempted=True, lapses=3, recent_fails=3)
    ok = PracticeCandidate(2, attempted=True, lapses=0, recent_fails=0)
    other = PracticeCandidate(3, attempted=False, lapses=0, recent_fails=0)
    rng = random.Random(1)
    counts = Counter(
        pick_practice([weak, ok, other], exclude_id=None, rng=rng) for _ in range(2000)
    )
    assert counts[1] > counts[2] > counts[3] > 0
    assert all(pick_practice([weak, ok, other], exclude_id=1, rng=rng) != 1 for _ in range(200))
    # The only candidate is served even if it was just shown; none at all -> None.
    assert pick_practice([weak], exclude_id=1) == 1
    assert pick_practice([], exclude_id=None) is None


def test_practice_candidates_signals(factory: sessionmaker[Session]) -> None:  # noqa: F811
    new, good, weak, reported, learned = make_puzzles(
        factory, [(30, 1), (30, 2), (30, 3), (30, 4), (30, 5)]
    )
    solve(factory, good, NOW - timedelta(days=60))
    solve(factory, weak, NOW - timedelta(days=60))
    solve(factory, weak, NOW - timedelta(days=50), "failed")  # a lapse, but not recent
    practise(factory, weak, NOW - timedelta(days=2), "revealed")  # a recent fail (practice)
    solve(factory, weak, NOW - timedelta(days=40), "failed")  # older than 30 days: not recent
    retire(factory, learned, 200)
    with factory() as session:
        session.get_one(Puzzle, reported).reported_at = NOW
        session.commit()
        cands = {c.puzzle_id: c for c in practice_candidates(session, DEFAULT_USER_ID, NOW)}
    assert set(cands) == {new, good, weak}
    assert cands[new] == PracticeCandidate(new, False, 0, 0)
    assert cands[good] == PracticeCandidate(good, True, 0, 0)
    assert cands[weak] == PracticeCandidate(weak, True, 2, 1)


def test_practice_puzzle_selection(factory: sessionmaker[Session]) -> None:  # noqa: F811
    a, b = make_puzzles(factory, [(30, 1), (30, 2)])
    with factory() as session:
        sel = practice_puzzle(session, DEFAULT_USER_ID, NOW, exclude_id=a)
        assert (sel.kind, sel.puzzle.id) == ("practice", b)
        assert practice_puzzle(session, DEFAULT_USER_ID, NOW, exclude_id=b).puzzle.id == a
        assert practice_puzzle(session, DEFAULT_USER_ID + 1, NOW).puzzle is None


# --- Retirement ----------------------------------------------------------------------------


def test_retired_puzzles_leave_the_session_and_count_as_learned(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    set_new_per_day(factory, 0)
    keep, almost, gone = make_puzzles(factory, [(30, 1), (30, 2), (30, 3)])
    for pid in (keep, almost, gone):
        solve(factory, pid, NOW - timedelta(days=3), "failed")  # all due
    with factory() as session:
        # Due now, with intervals at / just past the 120-day default: retirement wins.
        for pid, days in ((almost, 120), (gone, 121)):
            row = session.get_one(PuzzleSrs, pid)
            row.due = NOW - timedelta(days=1)
            row.last_review = row.due - timedelta(days=days)
        session.commit()
        assert interval_days(session.get_one(PuzzleSrs, gone)) == 121
    sel = pick(factory, NOW)
    assert (sel.progress.reviews_total, sel.progress.learned, sel.progress.puzzles_total) == (
        2,
        1,
        2,
    )
    served = set()
    for _ in range(2):
        sel = pick(factory, NOW)
        served.add(sel.puzzle.id)
        solve(factory, sel.puzzle.id, NOW)
    assert served == {keep, almost}
    with factory() as session:
        assert gone not in {c.puzzle_id for c in practice_candidates(session, DEFAULT_USER_ID, NOW)}


def test_retirement_threshold_is_a_setting(factory: sessionmaker[Session]) -> None:  # noqa: F811
    a, b = make_puzzles(factory, [(30, 1), (30, 2)])
    retire(factory, a, 40)
    retire(factory, b, 10)
    with factory() as session:
        assert session.scalars(learned_puzzles(DEFAULT_USER_ID)).all() == []
        session.add(
            TrainingSettings(
                user_id=DEFAULT_USER_ID, new_per_day=10, timezone="UTC", retire_after_days=30
            )
        )
        session.commit()
        assert [p.id for p in session.scalars(learned_puzzles(DEFAULT_USER_ID))] == [a]
        # Reported puzzles aren't "learned" (they're hidden).
        session.get_one(Puzzle, a).reported_at = NOW
        session.commit()
        assert session.scalars(learned_puzzles(DEFAULT_USER_ID)).all() == []


# --- API --------------------------------------------------------------------------------


def test_practice_api(client: TestClient, factory: sessionmaker[Session]) -> None:  # noqa: F811
    assert client.get("/api/train/practice").json()["puzzle"] is None
    a, b = make_puzzles(factory, [(30, 1), (30, 2)])
    body = client.get("/api/train/practice", params={"exclude": a}).json()
    assert (body["kind"], body["puzzle"]["id"]) == ("practice", b)
    assert body["progress"]["learned"] == 0
    assert "prev_fen" in body["puzzle"]

    # Practice attempt on a new puzzle: graded, not scheduled.
    res = client.post(
        f"/api/puzzles/{b}/attempts",
        json={"result": "failed", "time_taken_ms": 1000, "mode": "practice"},
    )
    assert res.status_code == 201
    out = res.json()
    assert (out["mode"], out["grade"], out["next_due"], out["interval_days"]) == (
        "practice",
        "again",
        None,
        None,
    )
    assert srs_row(factory, b) is None
    session_progress = client.get("/api/train/next").json()["progress"]
    assert session_progress["new_done"] == 0

    # Session attempt, then practice: the practice response reports the unchanged schedule.
    s = client.post(
        f"/api/puzzles/{a}/attempts", json={"result": "correct", "time_taken_ms": 20_000}
    )
    assert s.json()["mode"] == "session"
    p = client.post(
        f"/api/puzzles/{a}/attempts",
        json={"result": "failed", "time_taken_ms": 1000, "mode": "practice"},
    ).json()
    assert (p["next_due"], p["interval_days"]) == (s.json()["next_due"], s.json()["interval_days"])
    bad = {"result": "correct", "time_taken_ms": 1, "mode": "cram"}
    assert client.post(f"/api/puzzles/{a}/attempts", json=bad).status_code == 422

    # Retired puzzles show up as learned and leave practice.
    retire(factory, a, 365)
    body = client.get("/api/train/practice", params={"exclude": b}).json()
    assert body["puzzle"]["id"] == b  # the only one left
    assert body["progress"]["learned"] == 1
    assert client.get("/api/train/next").json()["progress"]["learned"] == 1
