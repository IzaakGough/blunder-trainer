"""Trainer API: next-puzzle selection and attempt recording (Postgres; no engine)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app import detect
from app.models import DEFAULT_USER_ID, PuzzleAttempt
from app.puzzles import detect_for_game
from app.training import select_next_puzzle
from tests.conftest import make_client
from tests.detector_fixtures import quiet
from tests.test_puzzles import (  # noqa: F401  (fixtures)
    add_game,
    clean_db,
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
    assert client.get("/api/train/next").json() == {"puzzle": None}


def test_next_puzzle_serves_unattempted_newest_first_then_random(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    old = add_game(factory, two_puzzle_rows(), ext="old00001", played_day=1)
    new = add_game(factory, two_puzzle_rows()[:12], ext="new00001", played_day=5)
    detect.run(factory)

    seen = []
    for _ in range(3):
        p = next_puzzle(client)
        seen.append((p["game_id"], p["ply"]))
        assert attempt(client, p["id"]).status_code == 201
    assert seen == [(new, 11), (old, 11), (old, 15)]

    # All attempted: random, but never the one just shown (when there is another).
    ids = {p["id"] for p in client.get("/api/puzzles").json()["items"]}
    for current in ids:
        for _ in range(5):
            p = next_puzzle(client, exclude=current)
            assert p["id"] in ids - {current}


def test_exclude_falls_back_to_the_only_puzzle(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    add_game(factory, two_puzzle_rows()[:12])
    detect.run(factory)
    only = next_puzzle(client)["id"]
    assert next_puzzle(client, exclude=only)["id"] == only  # unattempted, then random
    attempt(client, only, "failed")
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
    with factory() as session:
        row = session.scalars(select(PuzzleAttempt)).one()
    assert (row.user_id, row.puzzle_id, row.result) == (DEFAULT_USER_ID, pid, "revealed")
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


def test_select_next_puzzle_scopes_to_user(factory: sessionmaker[Session]) -> None:  # noqa: F811
    add_game(factory, two_puzzle_rows()[:12])
    detect.run(factory)
    with factory() as session:
        assert select_next_puzzle(session, DEFAULT_USER_ID) is not None
        assert select_next_puzzle(session, DEFAULT_USER_ID + 1) is None
        assert session.scalar(select(func.count()).select_from(PuzzleAttempt)) == 0
