"""Reporting bad puzzles (#12): API, exclusion from training, detector re-run preservation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app import detect
from app.models import Puzzle, PuzzleAttempt, PuzzleSrs
from app.puzzles import detect_for_game
from app.training import daily_session, record_attempt
from tests.conftest import make_client
from tests.test_puzzles import (  # noqa: F401  (fixtures)
    add_game,
    clean_db,
    factory,
    puzzles,
    two_puzzle_rows,
)


@pytest.fixture
def client(clean_db: Engine) -> TestClient:  # noqa: F811
    return make_client(clean_db)


def _ids(factory: sessionmaker[Session], gid: int) -> list[int]:  # noqa: F811
    with factory() as session:
        return [p.id for p in puzzles(session, gid)]


def test_report_and_restore(client: TestClient, factory: sessionmaker[Session]) -> None:  # noqa: F811
    gid = add_game(factory, two_puzzle_rows())
    detect.run(factory)
    pid, other = _ids(factory, gid)

    r = client.put(f"/api/puzzles/{pid}/report", json={"reason": " wrong solution "})
    assert r.status_code == 200
    body = r.json()
    assert (body["puzzle_id"], body["report_reason"]) == (pid, "wrong solution")
    first_at = body["reported_at"]
    assert first_at is not None

    # Idempotent: original timestamp kept; a new reason replaces, no reason keeps it.
    again = client.put(f"/api/puzzles/{pid}/report", json={}).json()
    assert (again["reported_at"], again["report_reason"]) == (first_at, "wrong solution")
    again = client.put(f"/api/puzzles/{pid}/report", json={"reason": "ambiguous"}).json()
    assert (again["reported_at"], again["report_reason"]) == (first_at, "ambiguous")

    listed = client.get("/api/puzzles").json()["items"]
    flagged = {p["id"]: (p["reported_at"] is not None, p["report_reason"]) for p in listed}
    assert flagged == {pid: (True, "ambiguous"), other: (False, None)}
    only = client.get("/api/puzzles", params={"reported": "true"}).json()
    assert (only["total"], [p["id"] for p in only["items"]]) == (1, [pid])
    unreported = client.get("/api/puzzles", params={"reported": "false"}).json()
    assert [p["id"] for p in unreported["items"]] == [other]

    restored = client.delete(f"/api/puzzles/{pid}/report")
    assert restored.status_code == 200
    assert restored.json() == {"puzzle_id": pid, "reported_at": None, "report_reason": None}
    assert client.delete(f"/api/puzzles/{pid}/report").status_code == 200  # idempotent
    assert client.get("/api/puzzles", params={"reported": "true"}).json()["total"] == 0


def test_report_unknown_puzzle_is_404(client: TestClient) -> None:
    assert client.put("/api/puzzles/999999/report", json={}).status_code == 404
    assert client.delete("/api/puzzles/999999/report").status_code == 404


def test_report_reason_is_length_limited(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    gid = add_game(factory, two_puzzle_rows())
    detect.run(factory)
    pid = _ids(factory, gid)[0]
    assert client.put(f"/api/puzzles/{pid}/report", json={"reason": "x" * 501}).status_code == 422


def test_reported_puzzles_are_excluded_from_the_session(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    gid = add_game(factory, two_puzzle_rows())
    detect.run(factory)
    first = client.get("/api/train/next").json()
    pid = first["puzzle"]["id"]
    assert first["progress"]["puzzles_total"] == 2

    client.put(f"/api/puzzles/{pid}/report", json={"reason": "not a real tactic"})
    body = client.get("/api/train/next", params={"exclude": pid}).json()
    assert body["puzzle"]["id"] != pid
    assert body["progress"]["puzzles_total"] == 1
    assert body["progress"]["new_total"] == 1
    # Even when it is the only other candidate, the reported one is never the fallback.
    other = body["puzzle"]["id"]
    client.put(f"/api/puzzles/{other}/report", json={})
    body = client.get("/api/train/next", params={"exclude": other}).json()
    assert body["puzzle"] is None
    assert body["progress"]["puzzles_total"] == 0

    # Reporting records no attempt.
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PuzzleAttempt)) == 0
    assert sorted(_ids(factory, gid)) == sorted([pid, other])


def test_reported_due_review_is_hidden_and_restore_keeps_srs(
    factory: sessionmaker[Session],  # noqa: F811
    client: TestClient,
) -> None:
    gid = add_game(factory, two_puzzle_rows())
    detect.run(factory)
    now = datetime.now(UTC)
    with factory() as session:
        p = puzzles(session, gid)[0]
        record_attempt(session, p, "failed", 5000, now=now - timedelta(days=3))
        session.commit()
        pid = p.id
        srs_before = session.get_one(PuzzleSrs, pid)
        state_before = (srs_before.due, srs_before.reps, srs_before.lapses, srs_before.stability)
        assert daily_session(session, 1, now).puzzle.id == pid  # due review comes first

    client.put(f"/api/puzzles/{pid}/report", json={})
    with factory() as session:
        sel = daily_session(session, 1, now)
        assert sel.puzzle is None or sel.puzzle.id != pid
        assert sel.progress.reviews_total == 0

    client.delete(f"/api/puzzles/{pid}/report")
    with factory() as session:
        srs = session.get_one(PuzzleSrs, pid)
        assert (srs.due, srs.reps, srs.lapses, srs.stability) == state_before
        assert daily_session(session, 1, now).puzzle.id == pid


def test_detector_rerun_preserves_reports(factory: sessionmaker[Session]) -> None:  # noqa: F811
    gid = add_game(factory, two_puzzle_rows())
    with factory() as session:
        detect_for_game(session, gid)
        p = puzzles(session, gid)[0]
        at = datetime(2026, 1, 2, tzinfo=UTC)
        p.reported_at, p.report_reason = at, "ambiguous"
        session.commit()
        pid = p.id

        detect_for_game(session, gid)
        session.commit()
        session.expire_all()
        p = session.get_one(Puzzle, pid)
        assert (p.reported_at, p.report_reason) == (at, "ambiguous")
