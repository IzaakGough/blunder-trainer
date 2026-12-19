"""Auto-sync staleness, the concurrent-sync guard and backfill (Lichess faked, no network)."""

import copy
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.db import get_engine
from app.importers import get_importers
from app.main import create_app
from app.models import DEFAULT_USER_ID, AnalysisJob, Game, SyncState
from app.sync import (
    SyncInProgressError,
    acquire_sync_lock,
    backfill_source,
    get_import_settings,
    is_stale,
    sync_source,
)
from tests.lichess_fake import USERNAME, FakeLichess, load_fixture

NEWEST = datetime.fromtimestamp(1797000000, tz=UTC)
DAY_MS = 86_400_000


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
def fake() -> FakeLichess:
    return FakeLichess()


@pytest.fixture
def client(clean_db: Engine, fake: FakeLichess) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: clean_db
    app.dependency_overrides[get_importers] = lambda: {"lichess": fake.importer()}
    return TestClient(app)


def _configure(client: TestClient, **overrides) -> None:
    body = client.get("/api/settings").json() | {"lichess_username": USERNAME} | overrides
    assert client.put("/api/settings", json=body).status_code == 200


def daily_blitz_games(n: int) -> list[dict[str, Any]]:
    """`n` accepted blitz games, one per day going back from NEWEST."""
    base = load_fixture()[0]
    games = []
    for i in range(n):
        g = copy.deepcopy(base)
        g["id"] = f"gDay{i:04d}"
        g["createdAt"] = base["createdAt"] - i * DAY_MS
        games.append(g)
    return games


def _ms(dt: datetime) -> str:
    return str(int(dt.timestamp() * 1000))


def _game_ids(session: Session) -> list[str]:
    return list(session.scalars(select(Game.external_id).order_by(Game.played_at.desc())))


def _jobs_for_all_games(session: Session) -> bool:
    games = session.scalar(select(func.count()).select_from(Game))
    jobs = session.scalar(select(func.count()).select_from(AnalysisJob))
    return games == jobs


# --- staleness / auto-sync status ---


def test_is_stale_threshold() -> None:
    now = NEWEST
    ten = timedelta(minutes=10)
    assert is_stale(None, now, ten)
    assert not is_stale(now - timedelta(minutes=9, seconds=59), now, ten)
    assert is_stale(now - ten, now, ten)
    assert is_stale(now - timedelta(hours=1), now, ten)


def test_sync_status_reports_staleness(client: TestClient, clean_db: Engine) -> None:
    status = client.get("/api/sync/status").json()
    assert status == {
        "configured": False,
        "last_synced_at": None,
        "stale": False,
        "stale_after_seconds": 600.0,
    }

    _configure(client)
    assert client.get("/api/sync/status").json()["stale"] is True  # never synced

    assert client.post("/api/sync").status_code == 200
    status = client.get("/api/sync/status").json()
    assert status["configured"] is True
    assert status["last_synced_at"] is not None
    assert status["stale"] is False

    with clean_db.begin() as conn:
        conn.execute(text("UPDATE sync_state SET last_synced_at = now() - interval '11 minutes'"))
    assert client.get("/api/sync/status").json()["stale"] is True


# --- concurrent-sync guard ---


def test_sync_refuses_while_lock_is_held(clean_db: Engine, fake: FakeLichess) -> None:
    with Session(clean_db) as holder, Session(clean_db) as session:
        acquire_sync_lock(holder, DEFAULT_USER_ID, "lichess")
        settings = get_import_settings(session, DEFAULT_USER_ID)
        with pytest.raises(SyncInProgressError):
            sync_source(
                session, fake.importer(), USERNAME, user_id=DEFAULT_USER_ID, settings=settings
            )
        session.rollback()
        with pytest.raises(SyncInProgressError):
            backfill_source(
                session,
                fake.importer(),
                USERNAME,
                user_id=DEFAULT_USER_ID,
                settings=settings,
                batch_size=10,
            )
        session.rollback()
        assert fake.requests == []  # never reached Lichess

        holder.commit()  # releases the transaction-level lock
        result = sync_source(
            session, fake.importer(), USERNAME, user_id=DEFAULT_USER_ID, settings=settings
        )
        assert result.source == "lichess"


def test_concurrent_api_syncs_one_wins(client: TestClient, clean_db: Engine) -> None:
    """A sync blocked mid-fetch holds the lock: a second sync and a backfill get 409."""
    _configure(client, initial_days=3650)
    entered, release = threading.Event(), threading.Event()
    slow = FakeLichess()
    inner = slow.handler

    def blocking(request: httpx.Request) -> httpx.Response:
        entered.set()
        assert release.wait(10)
        return inner(request)

    slow.handler = blocking  # type: ignore[method-assign]
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: clean_db
    app.dependency_overrides[get_importers] = lambda: {"lichess": slow.importer()}
    slow_client = TestClient(app)

    first: dict[str, Any] = {}
    t = threading.Thread(target=lambda: first.update(resp=slow_client.post("/api/sync")))
    t.start()
    try:
        assert entered.wait(10)
        second = client.post("/api/sync")
        assert second.status_code == 409
        assert "already running" in second.json()["detail"]
        assert client.post("/api/sync/backfill").status_code == 409
    finally:
        release.set()
        t.join(10)
    assert first["resp"].status_code == 200
    assert first["resp"].json()["results"][0]["imported"] == 3
    assert client.post("/api/sync").status_code == 200  # lock released


# --- backfill ---


def test_backfill_with_no_games_starts_before_initial_window(
    clean_db: Engine, fake: FakeLichess
) -> None:
    now = NEWEST + timedelta(days=10)
    with Session(clean_db) as session:
        settings = get_import_settings(session, DEFAULT_USER_ID)
        settings.initial_days = 5
        result = backfill_source(
            session,
            fake.importer(),
            USERNAME,
            user_id=DEFAULT_USER_ID,
            settings=settings,
            batch_size=200,
            now=now,
        )
        params = fake.requests[0].url.params
        assert params["until"] == _ms(now - timedelta(days=5))
        assert "since" not in params
        assert params["max"] == "200"
        # Default filters: standard blitz/rapid/classical only (no bullet, 960, aborted...).
        assert (result.fetched, result.imported, result.more_remaining) == (3, 3, False)
        assert _game_ids(session) == ["gBlitzW1", "gRapidB2", "gClassi6"]
        assert _jobs_for_all_games(session)
        # Backfill doesn't touch the incremental-sync watermark.
        assert session.scalars(select(SyncState)).all() == []


def test_backfill_batches_older_games_and_queues_analysis(
    client: TestClient, fake: FakeLichess
) -> None:
    fake.games = daily_blitz_games(7)
    # Initial window: newest 2 games only.
    _configure(client, initial_days=3650, initial_max_games=2)
    assert client.post("/api/sync").json()["total_games"] == 2
    watermark_request = len(fake.requests)

    first = client.post("/api/sync/backfill", params={"batch_size": 3}).json()
    assert first == {
        "results": [{"source": "lichess", "fetched": 3, "imported": 3, "more_remaining": True}],
        "total_games": 5,
    }
    oldest_before = NEWEST - timedelta(days=1)  # gDay0001
    assert fake.requests[watermark_request].url.params["until"] == _ms(
        oldest_before - timedelta(milliseconds=1)
    )

    second = client.post("/api/sync/backfill", params={"batch_size": 3}).json()
    assert second["results"][0] == {
        "source": "lichess",
        "fetched": 2,
        "imported": 2,
        "more_remaining": False,
    }
    assert second["total_games"] == 7

    third = client.post("/api/sync/backfill", params={"batch_size": 3}).json()
    assert third["results"][0]["imported"] == 0
    assert third["results"][0]["more_remaining"] is False

    games = client.get("/api/games").json()["items"]
    assert [g["external_id"] for g in games] == [f"gDay{i:04d}" for i in range(7)]
    assert all(g["analysis_status"] == "pending" for g in games)

    # The incremental watermark still points at the newest game.
    client.post("/api/sync")
    assert fake.requests[-1].url.params["since"] == _ms(NEWEST + timedelta(milliseconds=1))


def test_backfill_default_batch_size(client: TestClient, fake: FakeLichess) -> None:
    _configure(client)
    client.post("/api/sync/backfill")
    assert fake.requests[-1].url.params["max"] == "200"


def test_backfill_applies_import_filters(client: TestClient, fake: FakeLichess) -> None:
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    # Shift the fixture to ~1 year ago, before the default 90-day initial window.
    shift = now_ms - 365 * DAY_MS - fake.games[0]["createdAt"]
    for g in fake.games:
        g["createdAt"] += shift
    _configure(client, casual=False, speeds=["blitz", "rapid", "classical", "bullet"])
    resp = client.post("/api/sync/backfill").json()
    assert resp["results"][0]["imported"] == 2
    ids = [g["external_id"] for g in client.get("/api/games").json()["items"]]
    assert ids == ["gBlitzW1", "gBullet3"]  # rated only, bullet enabled, no 960/aborted
    assert fake.requests[-1].url.params["rated"] == "true"


def test_backfill_requires_username(client: TestClient) -> None:
    assert client.post("/api/sync/backfill").status_code == 400


def test_backfill_dedupes_overlapping_games(clean_db: Engine, fake: FakeLichess) -> None:
    """Even if the source returned games we already have, they're not stored twice."""
    with Session(clean_db) as session:
        settings = get_import_settings(session, DEFAULT_USER_ID)
        settings.initial_days = 3650
        sync_source(session, fake.importer(), USERNAME, user_id=DEFAULT_USER_ID, settings=settings)
        # Keep only the newest game, then have the source ignore `until`: it returns it again.
        session.execute(text("DELETE FROM games WHERE external_id <> 'gBlitzW1'"))
        session.commit()

        ignoring_until = FakeLichess()
        inner = ignoring_until.handler

        def handler(request: httpx.Request) -> httpx.Response:
            return inner(httpx.Request(request.method, request.url.copy_remove_param("until")))

        ignoring_until.handler = handler  # type: ignore[method-assign]
        result = backfill_source(
            session,
            ignoring_until.importer(),
            USERNAME,
            user_id=DEFAULT_USER_ID,
            settings=settings,
            batch_size=200,
        )
        assert (result.fetched, result.imported) == (3, 2)
        assert sorted(_game_ids(session)) == ["gBlitzW1", "gClassi6", "gRapidB2"]
        assert _jobs_for_all_games(session)
