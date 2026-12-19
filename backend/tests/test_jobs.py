"""Analysis job queue + worker against Postgres (fake engine)."""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import jobs
from app.config import Settings
from app.db import get_engine
from app.importers import get_importers
from app.main import create_app
from app.models import DEFAULT_USER_ID, AnalysisJob, Game, PlyAnalysis
from app.worker import Worker
from tests.fake_engine import FakeEngine
from tests.lichess_fake import USERNAME, FakeLichess
from tests.test_analysis import SCHOLARS_CLOCKS, SCHOLARS_PGN

LEASE = 60
MAX_ATTEMPTS = 2


@pytest.fixture
def clean_db(db_engine: Engine) -> Iterator[Engine]:
    def reset() -> None:
        with db_engine.begin() as conn:
            conn.execute(text("TRUNCATE games, import_settings, sync_state CASCADE"))
            conn.execute(text("UPDATE users SET lichess_username = NULL"))

    reset()
    yield db_engine
    reset()


@pytest.fixture
def factory(clean_db: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=clean_db, expire_on_commit=False)


def add_games(factory: sessionmaker[Session], n: int, *, enqueue: bool = True) -> list[int]:
    with factory() as session:
        games = [
            Game(
                user_id=DEFAULT_USER_ID,
                source="lichess",
                external_id=f"g{i:07d}",
                url=f"https://lichess.org/g{i:07d}",
                played_at=datetime(2026, 12, 1, tzinfo=UTC),
                variant="standard",
                speed="blitz",
                rated=True,
                time_control="300+0",
                base_seconds=300,
                increment_seconds=0,
                my_color="white",
                my_name="me",
                opponent_name="them",
                result="1-0",
                outcome="win",
                pgn=SCHOLARS_PGN,
                clocks=SCHOLARS_CLOCKS,
            )
            for i in range(n)
        ]
        session.add_all(games)
        session.flush()
        ids = [g.id for g in games]
        if enqueue:
            jobs.enqueue_analysis(session, DEFAULT_USER_ID, ids)
        session.commit()
    return ids


def claim(session: Session, worker: str) -> jobs.ClaimedJob | None:
    return jobs.claim_next(session, worker, lease_seconds=LEASE, max_attempts=MAX_ATTEMPTS)


def job_for(session: Session, game_id: int) -> AnalysisJob:
    session.expire_all()
    return session.scalars(select(AnalysisJob).where(AnalysisJob.game_id == game_id)).one()


def expire_lease(engine: Engine, job_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE analysis_jobs SET heartbeat_at = now() - interval '1 hour' WHERE id = :i"),
            {"i": job_id},
        )


# --- queue semantics -------------------------------------------------------------------


def test_enqueue_is_idempotent(factory: sessionmaker[Session]) -> None:
    ids = add_games(factory, 2)
    with factory() as session:
        assert jobs.enqueue_analysis(session, DEFAULT_USER_ID, ids) == 0
        session.commit()
        assert jobs.progress(session, DEFAULT_USER_ID) == jobs.Progress(pending=2)


def test_claim_takes_oldest_pending_and_marks_running(factory: sessionmaker[Session]) -> None:
    ids = add_games(factory, 2)
    with factory() as session:
        job = claim(session, "w1")
        assert job is not None and (job.game_id, job.attempts) == (ids[0], 1)
        row = job_for(session, ids[0])
        assert (row.status, row.worker_id) == ("running", "w1")
        assert row.started_at is not None and row.heartbeat_at is not None
        assert claim(session, "w1").game_id == ids[1]
        assert claim(session, "w1") is None


def test_claim_skips_jobs_locked_by_another_claimer(
    factory: sessionmaker[Session], clean_db: Engine
) -> None:
    ids = add_games(factory, 2)
    # Another worker is mid-claim: it holds the row lock on the first job.
    with clean_db.connect() as other:
        other.execute(
            text("SELECT id FROM analysis_jobs WHERE game_id = :g FOR UPDATE"), {"g": ids[0]}
        )
        with factory() as session:
            job = claim(session, "w2")
        assert job is not None and job.game_id == ids[1]
        other.rollback()


def test_concurrent_claimers_never_share_a_job(factory: sessionmaker[Session]) -> None:
    ids = add_games(factory, 30)
    claimed: dict[str, list[int]] = {}
    barrier = threading.Barrier(5)

    def run(name: str) -> None:
        got = claimed.setdefault(name, [])
        barrier.wait()
        with factory() as session:
            while (job := claim(session, name)) is not None:
                got.append(job.game_id)

    threads = [threading.Thread(target=run, args=(f"w{i}",)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    every = [g for got in claimed.values() for g in got]
    assert sorted(every) == sorted(ids)  # each job claimed exactly once
    with factory() as session:
        assert jobs.progress(session, DEFAULT_USER_ID) == jobs.Progress(running=30)


def test_stuck_running_job_is_requeued_then_failed(
    factory: sessionmaker[Session], clean_db: Engine
) -> None:
    [gid] = add_games(factory, 1)
    with factory() as session:
        first = claim(session, "crashed")
        expire_lease(clean_db, first.id)
        # The crashed worker's job is recovered and handed to the next claimer.
        second = claim(session, "w2")
        assert (second.id, second.attempts) == (first.id, 2)
        # The old owner can no longer touch it.
        assert not jobs.heartbeat(session, first.id, "crashed")
        assert not jobs.mark_done(session, first.id, "crashed", engine=None)
        session.rollback()

        expire_lease(clean_db, first.id)
        assert claim(session, "w3") is None  # out of attempts: failed, not re-queued
        row = job_for(session, gid)
        assert row.status == "failed"
        assert "lease expired" in row.error
        assert row.finished_at is not None


def test_fresh_heartbeat_keeps_the_lease(factory: sessionmaker[Session]) -> None:
    add_games(factory, 1)
    with factory() as session:
        job = claim(session, "w1")
        assert jobs.heartbeat(session, job.id, "w1")
        assert jobs.recover_stale(session, lease_seconds=LEASE, max_attempts=MAX_ATTEMPTS) == 0


def test_failure_is_recorded_and_retryable(factory: sessionmaker[Session]) -> None:
    [gid] = add_games(factory, 1)
    with factory() as session:
        job = claim(session, "w1")
        assert jobs.mark_failed(session, job.id, "w1", "boom")
        row = job_for(session, gid)
        assert (row.status, row.error, row.worker_id) == ("failed", "boom", None)
        assert claim(session, "w1") is None  # failed jobs are not picked up on their own

        assert jobs.retry_failed(session, DEFAULT_USER_ID) == 1
        row = job_for(session, gid)
        assert (row.status, row.error, row.attempts) == ("pending", None, 0)
        assert claim(session, "w1").id == job.id


def test_release_returns_job_without_using_an_attempt(factory: sessionmaker[Session]) -> None:
    [gid] = add_games(factory, 1)
    with factory() as session:
        job = claim(session, "w1")
        assert jobs.release(session, job.id, "w1")
        row = job_for(session, gid)
        assert (row.status, row.attempts, row.worker_id) == ("pending", 0, None)


# --- worker -----------------------------------------------------------------------------


def make_worker(factory: sessionmaker[Session], engine: FakeEngine, name: str = "w1") -> Worker:
    settings = Settings(job_lease_seconds=LEASE, job_max_attempts=MAX_ATTEMPTS)
    return Worker(factory, lambda: engine, settings, worker_id=name)


def test_worker_analyses_and_stores_every_ply(factory: sessionmaker[Session]) -> None:
    [gid] = add_games(factory, 1)
    engine = FakeEngine()
    worker = make_worker(factory, engine)
    assert worker.run_once()
    assert not worker.run_once()  # queue empty

    with factory() as session:
        row = job_for(session, gid)
        assert (row.status, row.engine, row.error) == ("done", "FakeFish 1", None)
        plies = session.scalars(
            select(PlyAnalysis).where(PlyAnalysis.game_id == gid).order_by(PlyAnalysis.ply)
        ).all()
    assert [p.move_san for p in plies] == ["e4", "e5", "Bc4", "Nc6", "Qh5", "Nf6", "Qxf7#"]
    assert len(engine.calls) == 8
    assert plies[0].lines[0]["move_uci"] == "a2a3"
    assert plies[-1].eval_after_mate == 0
    assert plies[3].clock_before == 298.0


def test_reanalysis_replaces_stored_rows(factory: sessionmaker[Session]) -> None:
    [gid] = add_games(factory, 1)
    worker = make_worker(factory, FakeEngine())
    worker.run_once()
    with factory() as session:
        session.execute(text("UPDATE analysis_jobs SET status = 'pending'"))
        session.commit()
    worker.run_once()
    with factory() as session:
        n = session.scalar(text("SELECT count(*) FROM ply_analyses WHERE game_id = :g"), {"g": gid})
    assert n == 7


def test_worker_records_engine_failure(factory: sessionmaker[Session]) -> None:
    [gid] = add_games(factory, 1)
    worker = make_worker(factory, FakeEngine(fail_on_call=3))
    assert worker.run_once()
    with factory() as session:
        row = job_for(session, gid)
        assert row.status == "failed"
        assert "RuntimeError: engine exploded" in row.error
        assert session.scalar(text("SELECT count(*) FROM ply_analyses")) == 0


def test_worker_releases_job_when_stopping(factory: sessionmaker[Session]) -> None:
    [gid] = add_games(factory, 1)
    engine = FakeEngine()
    worker = make_worker(factory, engine)
    real = engine.analyse

    def analyse_then_stop(board, **kw):
        worker.stop()
        return real(board, **kw)

    engine.analyse = analyse_then_stop  # type: ignore[method-assign]
    assert worker.run_once()
    with factory() as session:
        assert job_for(session, gid).status == "pending"


def test_two_workers_split_the_queue(factory: sessionmaker[Session]) -> None:
    ids = add_games(factory, 6)
    engines = [FakeEngine(), FakeEngine()]
    workers = [make_worker(factory, e, f"w{i}") for i, e in enumerate(engines)]

    def drain(w: Worker) -> None:
        while w.run_once():
            pass

    threads = [threading.Thread(target=drain, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Each game analysed exactly once in total (8 positions per game).
    assert sum(len(e.calls) for e in engines) == 8 * len(ids)
    with factory() as session:
        assert jobs.progress(session, DEFAULT_USER_ID) == jobs.Progress(done=6)


# --- API --------------------------------------------------------------------------------


@pytest.fixture
def client(clean_db: Engine) -> TestClient:
    fake = FakeLichess()
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: clean_db
    app.dependency_overrides[get_importers] = lambda: {"lichess": fake.importer()}
    return TestClient(app)


def test_sync_enqueues_jobs_and_progress_is_reported(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    body = client.get("/api/settings").json() | {"lichess_username": USERNAME, "initial_days": 3650}
    client.put("/api/settings", json=body)
    assert client.post("/api/sync").json()["total_games"] == 3

    progress = client.get("/api/analysis/progress").json()
    assert progress == {"total_games": 3, "analysed": 0, "pending": 3, "running": 0, "failed": 0}
    assert {g["analysis_status"] for g in client.get("/api/games").json()["items"]} == {"pending"}

    # A re-sync importing nothing new queues nothing new.
    client.post("/api/sync")
    assert client.get("/api/analysis/progress").json()["pending"] == 3

    make_worker(factory, FakeEngine()).run_once()
    progress = client.get("/api/analysis/progress").json()
    assert (progress["analysed"], progress["pending"]) == (1, 2)
    statuses = sorted(g["analysis_status"] for g in client.get("/api/games").json()["items"])
    assert statuses == ["done", "pending", "pending"]


def test_retry_endpoint_requeues_failed(client: TestClient, factory: sessionmaker[Session]) -> None:
    add_games(factory, 1)
    make_worker(factory, FakeEngine(fail_on_call=1)).run_once()
    assert client.get("/api/analysis/progress").json()["failed"] == 1
    progress = client.post("/api/analysis/retry").json()
    assert (progress["failed"], progress["pending"]) == (0, 1)
    assert client.get("/api/games").json()["items"][0]["analysis_status"] == "pending"
