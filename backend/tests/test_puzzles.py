"""Puzzle persistence, worker hook, re-run command and API (Postgres; no engine)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app import detect
from app.detector import DETECTOR_VERSION
from app.models import DEFAULT_USER_ID, Game, PlyAnalysis, Puzzle
from app.puzzles import detect_for_game
from tests.conftest import make_client
from tests.detector_fixtures import quiet, row
from tests.fake_engine import FakeEngine
from tests.test_jobs import add_games, make_worker


@pytest.fixture
def clean_db(db_engine: Engine) -> Iterator[Engine]:
    def reset() -> None:
        with db_engine.begin() as conn:
            conn.execute(
                text("TRUNCATE games, import_settings, sync_state, training_settings CASCADE")
            )

    reset()
    yield db_engine
    reset()


@pytest.fixture
def factory(clean_db: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=clean_db, expire_on_commit=False)


def two_puzzle_rows() -> list[dict]:
    """White (me) blunders at ply 11; Black errs at 14 and I miss it at 15."""
    rows = [quiet(n) for n in range(1, 11)]
    rows += [row(11, 60, 30), quiet(12, 70), quiet(13, 30)]
    rows += [row(14, 70, 40, played="g8f6"), row(15, 60, 30), quiet(16, 70)]
    return rows


def distinct(rows: list[dict], tag: str) -> list[dict]:
    """The same rows with different positions (`fen_before`), so they don't dedup."""
    return [r | {"fen_before": f"{tag}-{r['fen_before']}"} for r in rows]


def add_game(
    factory: sessionmaker[Session], rows: list[dict], *, ext: str = "abcd1234", played_day=1
) -> int:
    with factory() as session:
        game = Game(
            user_id=DEFAULT_USER_ID,
            source="lichess",
            external_id=ext,
            url=f"https://lichess.org/{ext}",
            played_at=datetime(2026, 12, played_day, tzinfo=UTC),
            variant="standard",
            speed="blitz",
            rated=True,
            time_control="300+0",
            base_seconds=300,
            increment_seconds=0,
            my_color="white",
            my_name="me",
            opponent_name="them",
            result="0-1",
            outcome="loss",
            pgn="",
            clocks=[],
        )
        session.add(game)
        session.flush()
        set_analysis(session, game.id, rows)
        session.commit()
        return game.id


def set_analysis(session: Session, game_id: int, rows: list[dict]) -> None:
    session.execute(text("DELETE FROM ply_analyses WHERE game_id = :g"), {"g": game_id})
    session.execute(insert(PlyAnalysis), [r | {"game_id": game_id} for r in rows])


def puzzles(session: Session, game_id: int) -> list[Puzzle]:
    session.expire_all()
    return list(
        session.scalars(select(Puzzle).where(Puzzle.game_id == game_id).order_by(Puzzle.ply))
    )


def test_detect_stores_both_types(factory: sessionmaker[Session]) -> None:
    gid = add_game(factory, two_puzzle_rows())
    with factory() as session:
        assert detect_for_game(session, gid) == 2
        session.commit()
        stored = puzzles(session, gid)
    assert [(p.ply, p.type) for p in stored] == [(11, "blunder"), (15, "missed_opportunity")]
    p = stored[1]
    assert (p.user_id, p.fen, p.my_color, p.prev_move_uci) == (1, "fen-15", "white", "g8f6")
    assert (p.best_move_uci, p.played_move_uci, p.played_move_san) == ("e2e4", "a2a3", "san-a2a3")
    assert p.best_line == ["e2e4", "h7h6", "a2a3"]
    assert p.win_before == pytest.approx(60, abs=0.2)
    assert p.detector_version == DETECTOR_VERSION
    assert p.created_at is not None


def test_rerun_is_idempotent_and_keeps_ids(factory: sessionmaker[Session]) -> None:
    gid = add_game(factory, two_puzzle_rows())
    with factory() as session:
        detect_for_game(session, gid)
        session.commit()
        before = [(p.id, p.ply, p.type, p.win_after_played) for p in puzzles(session, gid)]
        # Pretend an older detector produced them: a re-run restamps the version.
        session.execute(update(Puzzle).values(detector_version=0))
        session.commit()

        detect_for_game(session, gid)
        detect_for_game(session, gid)
        session.commit()
        after = puzzles(session, gid)
    assert [(p.id, p.ply, p.type, p.win_after_played) for p in after] == before
    assert {p.detector_version for p in after} == {DETECTOR_VERSION}


def test_rerun_drops_puzzles_no_longer_detected(factory: sessionmaker[Session]) -> None:
    gid = add_game(factory, two_puzzle_rows())
    with factory() as session:
        detect_for_game(session, gid)
        session.commit()
        kept_id = puzzles(session, gid)[1].id
        rows = two_puzzle_rows()
        rows[10] = quiet(11, 60)  # re-analysis says ply 11 was fine after all
        set_analysis(session, gid, rows)
        detect_for_game(session, gid)
        session.commit()
        assert [(p.id, p.ply) for p in puzzles(session, gid)] == [(kept_id, 15)]

        set_analysis(session, gid, [quiet(n) for n in range(1, 17)])
        assert detect_for_game(session, gid) == 0
        session.commit()
        assert puzzles(session, gid) == []


def test_detect_command_reruns_every_analysed_game(factory: sessionmaker[Session]) -> None:
    g1 = add_game(factory, two_puzzle_rows(), ext="g1")
    g2 = add_game(factory, [quiet(n) for n in range(1, 13)], ext="g2")
    assert detect.run(factory) == {g1: 2, g2: 0}
    assert detect.run(factory) == {g1: 2, g2: 0}
    assert detect.run(factory, [g2]) == {g2: 0}
    with factory() as session:
        assert session.scalar(text("SELECT count(*) FROM puzzles")) == 2


def test_worker_runs_the_detector_after_analysis(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    [gid] = add_games(factory, 1)
    calls: list[int] = []
    real = detect_for_game

    def spy(session: Session, game_id: int) -> int:
        calls.append(game_id)
        return real(session, game_id)

    monkeypatch.setattr("app.worker.detect_for_game", spy)
    assert make_worker(factory, FakeEngine()).run_once()
    assert calls == [gid]


def test_detector_failure_does_not_fail_the_job(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    [gid] = add_games(factory, 1)

    def boom(session: Session, game_id: int) -> int:
        raise RuntimeError("detector bug")

    monkeypatch.setattr("app.worker.detect_for_game", boom)
    assert make_worker(factory, FakeEngine()).run_once()
    with factory() as session:
        status = session.scalar(
            text("SELECT status FROM analysis_jobs WHERE game_id = :g"), {"g": gid}
        )
        assert status == "done"
        assert session.scalar(text("SELECT count(*) FROM ply_analyses")) == 7


@pytest.fixture
def client(clean_db: Engine) -> TestClient:
    return make_client(clean_db)


def test_puzzles_api_lists_puzzles_with_game_info(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    assert client.get("/api/puzzles").json() == {
        "total": 0,
        "detector_version": DETECTOR_VERSION,
        "items": [],
    }
    old = add_game(factory, two_puzzle_rows(), ext="old00001", played_day=1)
    new = add_game(factory, distinct(two_puzzle_rows()[:12], "new"), ext="new00001", played_day=5)
    detect.run(factory)

    body = client.get("/api/puzzles").json()
    assert body["total"] == 3
    assert [(p["game_id"], p["ply"]) for p in body["items"]] == [(new, 11), (old, 11), (old, 15)]
    p = body["items"][2]
    assert p["type"] == "missed_opportunity"
    assert p["lichess_url"] == "https://lichess.org/old00001#15"
    assert p["game_url"] == "https://lichess.org/old00001"
    assert (p["opponent_name"], p["time_control"], p["my_color"]) == ("them", "300+0", "white")
    assert (p["best_move_san"], p["played_move_san"], p["prev_move_uci"]) == (
        "e2e4",
        "san-a2a3",
        "g8f6",
    )
    assert p["win_before"] == pytest.approx(60, abs=0.2)
    assert p["detector_version"] == DETECTOR_VERSION

    missed = client.get("/api/puzzles", params={"type": "missed_opportunity"}).json()
    assert (missed["total"], [p["ply"] for p in missed["items"]]) == (1, [15])
    page = client.get("/api/puzzles", params={"limit": 1, "offset": 1}).json()
    assert (page["total"], [(p["game_id"], p["ply"]) for p in page["items"]]) == (3, [(old, 11)])
    assert client.get("/api/puzzles", params={"type": "nope"}).status_code == 422
