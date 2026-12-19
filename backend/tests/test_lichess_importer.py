"""Lichess normalisation + filtering against the recorded fixture. No DB, no network."""

from datetime import UTC, datetime

import pytest

from app.importers import ImporterError, ImportFilters
from app.importers.base import (
    clocks_from_pgn,
    outcome_for,
    parse_time_control,
    speed_from_time_control,
)
from app.importers.lichess import normalise_game
from tests.lichess_fake import USERNAME, FakeLichess, load_fixture


def _by_id() -> dict:
    return {g["id"]: g for g in load_fixture()}


def test_normalises_white_win() -> None:
    game = normalise_game(_by_id()["gBlitzW1"], USERNAME)
    assert game is not None
    assert game.source == "lichess"
    assert game.external_id == "gBlitzW1"
    assert game.url == "https://lichess.org/gBlitzW1"
    assert game.my_color == "white"
    assert game.my_name == "Test_Player"
    assert game.opponent_name == "Opponent_A"
    assert (game.my_rating, game.opponent_rating) == (1510, 1495)
    assert (game.result, game.outcome) == ("1-0", "win")
    assert (game.speed, game.rated, game.variant) == ("blitz", True, "standard")
    assert (game.time_control, game.base_seconds, game.increment_seconds) == ("180+2", 180, 2)
    assert game.played_at == datetime.fromtimestamp(1797000000, tz=UTC)
    assert game.pgn.startswith('[Event "Rated blitz game"]')


def test_clocks_are_per_ply_and_match_lichess_clock_array() -> None:
    raw = _by_id()["gBlitzW1"]
    game = normalise_game(raw, USERNAME)
    assert game is not None
    assert len(game.clocks) == 41  # one per ply
    assert game.clocks == [cs / 100 for cs in raw["clocks"]]


def test_normalises_black_loss_casual_with_url_orientation() -> None:
    game = normalise_game(_by_id()["gRapidB2"], USERNAME)
    assert game is not None
    assert (game.my_color, game.outcome, game.rated) == ("black", "loss", False)
    assert game.url == "https://lichess.org/gRapidB2/black"


def test_ai_opponent_and_draw() -> None:
    game = normalise_game(_by_id()["gClassi6"], USERNAME)
    assert game is not None
    assert game.opponent_name == "Stockfish level 3"
    assert game.opponent_rating is None
    assert game.outcome == "draw"


def test_username_match_is_case_insensitive() -> None:
    assert normalise_game(_by_id()["gBlitzW1"], "TEST_PLAYER") is not None


def test_skips_aborted_and_foreign_games() -> None:
    games = _by_id()
    assert normalise_game(games["gAbort05"], USERNAME) is None
    assert normalise_game(games["gBlitzW1"], "someone_else") is None


def test_correspondence_has_no_time_control() -> None:
    game = normalise_game(_by_id()["gCorres7"], USERNAME)
    assert game is not None
    assert (game.time_control, game.base_seconds, game.speed) == ("-", None, "correspondence")
    assert game.clocks and all(c is None for c in game.clocks)


def test_default_filters() -> None:
    f = ImportFilters()
    accepted = {
        g.external_id
        for raw in load_fixture()
        if (g := normalise_game(raw, USERNAME)) is not None and f.accepts(g)
    }
    # bullet, chess960, aborted, correspondence are out
    assert accepted == {"gBlitzW1", "gRapidB2", "gClassi6"}


def test_rated_only_and_casual_only_filters() -> None:
    games = [g for raw in load_fixture() if (g := normalise_game(raw, USERNAME))]
    rated = ImportFilters(rated=True, casual=False)
    casual = ImportFilters(rated=False, casual=True)
    assert {g.external_id for g in games if rated.accepts(g)} == {"gBlitzW1"}
    assert {g.external_id for g in games if casual.accepts(g)} == {"gRapidB2", "gClassi6"}


def test_fetch_sends_filters_to_lichess_and_filters_client_side() -> None:
    fake = FakeLichess()
    since = datetime(2026, 9, 1, tzinfo=UTC)
    games = list(fake.importer().fetch_games(USERNAME, filters=ImportFilters(), since=since))
    assert [g.external_id for g in games] == ["gBlitzW1", "gRapidB2", "gClassi6"]

    (req,) = fake.requests
    assert req.url.path == "/api/games/user/test_player"
    assert req.headers["accept"] == "application/x-ndjson"
    p = req.url.params
    assert p["perfType"] == "blitz,rapid,classical"
    assert p["clocks"] == "true" and p["pgnInJson"] == "true"
    assert p["since"] == str(int(since.timestamp() * 1000))
    assert "rated" not in p  # rated and casual both wanted
    assert "max" not in p


def test_fetch_respects_max_and_rated_param() -> None:
    fake = FakeLichess()
    filters = ImportFilters(speeds=frozenset({"blitz", "rapid", "bullet"}), casual=False)
    games = list(fake.importer().fetch_games(USERNAME, filters=filters, max_games=1))
    assert [g.external_id for g in games] == ["gBlitzW1"]
    assert fake.requests[0].url.params["rated"] == "true"
    assert fake.requests[0].url.params["max"] == "1"


def test_fetch_nothing_when_filters_exclude_everything() -> None:
    fake = FakeLichess()
    filters = ImportFilters(speeds=frozenset())
    assert list(fake.importer().fetch_games(USERNAME, filters=filters)) == []
    assert fake.requests == []


@pytest.mark.parametrize(("status", "message"), [(404, "not found"), (429, "rate limit")])
def test_fetch_errors_become_importer_errors(status: int, message: str) -> None:
    fake = FakeLichess(status=status)
    with pytest.raises(ImporterError, match=message):
        list(fake.importer().fetch_games(USERNAME, filters=ImportFilters()))


@pytest.mark.parametrize(
    ("tc", "expected"),
    [("180+2", (180, 2)), ("-", (None, None)), (None, (None, None)), ("x+y", (None, None))],
)
def test_parse_time_control(tc: str | None, expected: tuple) -> None:
    assert parse_time_control(tc) == expected


@pytest.mark.parametrize(
    ("base", "inc", "speed"),
    [
        (15, 0, "ultrabullet"),
        (60, 0, "bullet"),
        (120, 1, "bullet"),
        (180, 2, "blitz"),
        (600, 0, "rapid"),
        (900, 10, "rapid"),
        (1800, 0, "classical"),
        (None, None, "correspondence"),
    ],
)
def test_speed_from_time_control(base: int | None, inc: int | None, speed: str) -> None:
    assert speed_from_time_control(base, inc) == speed


def test_outcome_for() -> None:
    assert outcome_for("1-0", "white") == "win"
    assert outcome_for("1-0", "black") == "loss"
    assert outcome_for("0-1", "black") == "win"
    assert outcome_for("1/2-1/2", "white") == "draw"
    assert outcome_for("*", "white") is None


def test_clocks_from_pgn_handles_tenths_and_missing() -> None:
    pgn = "1. e4 { [%clk 0:03:00] } e5 { [%clk 0:02:59.5] } 2. Nf3 *"
    assert clocks_from_pgn(pgn) == [180.0, 179.5, None]
