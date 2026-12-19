"""Sync + games/settings API against Postgres, with Lichess faked from the fixture."""

import copy
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.db import get_engine
from app.importers import get_importers
from app.main import create_app
from app.models import DEFAULT_USER_ID, Game, SyncState
from app.sync import get_import_settings, sync_source
from tests.lichess_fake import USERNAME, FakeLichess, load_fixture

NEWEST = datetime.fromtimestamp(1797000000, tz=UTC)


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


def _configure(client: TestClient, **overrides) -> dict:
    body = client.get("/api/settings").json() | {"lichess_username": USERNAME} | overrides
    resp = client.put("/api/settings", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_settings_defaults(client: TestClient) -> None:
    assert client.get("/api/settings").json() == {
        "lichess_username": None,
        "speeds": ["blitz", "rapid", "classical"],
        "rated": True,
        "casual": True,
        "initial_days": 90,
        "initial_max_games": 200,
    }


def test_settings_update_round_trips(client: TestClient) -> None:
    saved = _configure(client, speeds=["bullet", "blitz"], casual=False, initial_days=30)
    assert saved["lichess_username"] == USERNAME
    assert sorted(saved["speeds"]) == ["blitz", "bullet"]
    assert client.get("/api/settings").json() == saved


def test_settings_reject_bad_input(client: TestClient) -> None:
    base = client.get("/api/settings").json()
    assert client.put("/api/settings", json=base | {"speeds": ["hyper"]}).status_code == 422
    assert client.put("/api/settings", json=base | {"lichess_username": "a b"}).status_code == 422
    assert client.put("/api/settings", json=base | {"initial_days": 0}).status_code == 422


def test_sync_requires_username(client: TestClient) -> None:
    resp = client.post("/api/sync")
    assert resp.status_code == 400
    assert "username" in resp.json()["detail"]


def test_sync_imports_filtered_games_and_lists_them(client: TestClient) -> None:
    _configure(client, initial_days=3650)
    resp = client.post("/api/sync")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "results": [{"source": "lichess", "fetched": 3, "imported": 3}],
        "total_games": 3,
    }

    page = client.get("/api/games").json()
    assert page["total"] == 3
    assert [g["external_id"] for g in page["items"]] == ["gBlitzW1", "gRapidB2", "gClassi6"]
    first = page["items"][0]
    assert first["opponent_name"] == "Opponent_A"
    assert first["outcome"] == "win"
    assert first["time_control"] == "180+2"
    assert first["url"] == "https://lichess.org/gBlitzW1"


def test_resync_imports_only_new_games(client: TestClient, fake: FakeLichess) -> None:
    _configure(client, initial_days=3650)
    client.post("/api/sync")

    again = client.post("/api/sync").json()
    assert again["results"][0]["imported"] == 0
    assert again["total_games"] == 3
    assert fake.requests[-1].url.params["since"] == str(int(NEWEST.timestamp() * 1000) + 1)
    assert "max" not in fake.requests[-1].url.params

    newer = copy.deepcopy(load_fixture()[0])
    newer["id"] = "gNewer08"
    newer["createdAt"] += 60_000
    fake.games.append(newer)
    third = client.post("/api/sync").json()
    assert third["results"][0]["imported"] == 1
    assert third["total_games"] == 4
    assert client.get("/api/games").json()["items"][0]["external_id"] == "gNewer08"


def test_duplicates_are_never_stored(clean_db: Engine, fake: FakeLichess) -> None:
    with Session(clean_db) as session:
        settings = get_import_settings(session, DEFAULT_USER_ID)
        settings.initial_days = 3650
        first = sync_source(
            session, fake.importer(), USERNAME, user_id=DEFAULT_USER_ID, settings=settings
        )
        # Forget the watermark: the same games come back but are not re-inserted.
        session.execute(text("UPDATE sync_state SET last_played_at = NULL"))
        second = sync_source(
            session, fake.importer(), USERNAME, user_id=DEFAULT_USER_ID, settings=settings
        )
        assert (first.imported, second.fetched, second.imported) == (3, 3, 0)
        assert len(session.scalars(select(Game)).all()) == 3


def test_first_sync_uses_initial_window(clean_db: Engine, fake: FakeLichess) -> None:
    now = NEWEST + timedelta(days=1)
    with Session(clean_db) as session:
        settings = get_import_settings(session, DEFAULT_USER_ID)
        settings.initial_max_games = 2
        result = sync_source(
            session, fake.importer(), USERNAME, user_id=DEFAULT_USER_ID, settings=settings, now=now
        )
        params = fake.requests[0].url.params
        assert params["since"] == str(int((now - timedelta(days=90)).timestamp() * 1000))
        assert params["max"] == "2"
        assert result.imported == 2
        state = session.scalars(select(SyncState)).one()
        assert (state.last_played_at, state.last_synced_at) == (NEWEST, now)


def test_stored_game_keeps_pgn_and_clocks(client: TestClient, clean_db: Engine) -> None:
    _configure(client, initial_days=3650)
    client.post("/api/sync")
    raw = load_fixture()[0]
    with Session(clean_db) as session:
        game = session.scalars(select(Game).where(Game.external_id == "gBlitzW1")).one()
    assert game.clocks == [cs / 100 for cs in raw["clocks"]]
    assert game.pgn.strip() == raw["pgn"].strip()
    assert (game.base_seconds, game.increment_seconds, game.my_color) == (180, 2, "white")


def test_changing_username_resets_watermark(client: TestClient, fake: FakeLichess) -> None:
    _configure(client, initial_days=3650)
    client.post("/api/sync")
    _configure(client, lichess_username="Other_Player", initial_days=3650)
    client.post("/api/sync")
    assert fake.requests[-1].url.path == "/api/games/user/Other_Player"
    assert "max" in fake.requests[-1].url.params  # initial window again


def test_source_failure_writes_nothing(client: TestClient, fake: FakeLichess) -> None:
    _configure(client)
    fake.status = 404
    resp = client.post("/api/sync")
    assert resp.status_code == 502
    assert "not found" in resp.json()["detail"]
    assert client.get("/api/games").json()["total"] == 0
