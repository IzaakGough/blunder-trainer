"""Puzzle dedup across games, occurrences and repeat-mistake lapses (Postgres; no engine)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app import detect
from app.models import Puzzle, PuzzleOccurrence, PuzzleSrs
from app.puzzles import detect_for_game
from app.training import daily_session, rebuild_srs, record_attempt
from tests.conftest import make_client
from tests.detector_fixtures import quiet, row
from tests.test_puzzles import (  # noqa: F401  (fixtures)
    add_game,
    clean_db,
    factory,
    set_analysis,
    two_puzzle_rows,
)

FEN = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - {} {}"


def day(d: int, hour: int = 12) -> datetime:
    return datetime(2026, 12, d, hour, tzinfo=UTC)


def blunder_rows(*, counters: tuple[int, int] = (2, 3), played: str = "a2a3") -> list[dict]:
    """A game where I (White) blunder at ply 11 in a real position."""
    rows = [quiet(n) for n in range(1, 11)]
    rows += [row(11, 60, 30, played=played), quiet(12, 70)]
    rows[10]["fen_before"] = FEN.format(*counters)
    return rows


def all_puzzles(session: Session) -> list[Puzzle]:
    session.expire_all()
    return list(session.scalars(select(Puzzle).order_by(Puzzle.id)))


def occurrences(session: Session, puzzle_id: int) -> list[PuzzleOccurrence]:
    return list(
        session.scalars(
            select(PuzzleOccurrence)
            .where(PuzzleOccurrence.puzzle_id == puzzle_id)
            .order_by(PuzzleOccurrence.game_id)
        )
    )


def run(f: sessionmaker[Session], game_id: int, now: datetime) -> None:
    with f() as session:
        detect_for_game(session, game_id, now=now)
        session.commit()


def solve(f: sessionmaker[Session], pid: int, at: datetime, result: str = "correct") -> None:
    with f() as session:
        record_attempt(session, session.get_one(Puzzle, pid), result, 20_000, now=at)
        session.commit()


def test_same_position_and_best_move_across_games_is_one_puzzle(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    g1 = add_game(factory, blunder_rows(counters=(2, 3)), ext="g1", played_day=1)
    g2 = add_game(factory, blunder_rows(counters=(6, 9), played="b2b3"), ext="g2", played_day=3)
    rows = blunder_rows()
    rows[10] = row(11, 60, 30, best="d2d4") | {"fen_before": FEN.format(2, 3)}
    g3 = add_game(factory, rows, ext="g3", played_day=5)  # same position, other best move
    detect.run(factory)

    with factory() as session:
        p, other = all_puzzles(session)
        assert [(o.game_id, o.ply, o.played_move_uci) for o in occurrences(session, p.id)] == [
            (g1, 11, "a2a3"),
            (g2, 11, "b2b3"),
        ]
        # Display data = the most recently played game's occurrence.
        assert (p.game_id, p.ply, p.played_move_uci, p.fen) == (g2, 11, "b2b3", FEN.format(6, 9))
        assert [(o.game_id, o.ply) for o in occurrences(session, other.id)] == [(g3, 11)]
        assert other.best_move_uci == "d2d4"


def test_occurrences_are_added_and_removed_on_reruns(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    g1 = add_game(factory, blunder_rows(), ext="g1", played_day=1)
    run(factory, g1, day(1))
    with factory() as session:
        [p] = all_puzzles(session)
    pid = p.id
    g2 = add_game(factory, blunder_rows(played="b2b3"), ext="g2", played_day=3)
    run(factory, g2, day(3))
    run(factory, g1, day(4))  # re-runs are idempotent
    run(factory, g2, day(4))
    with factory() as session:
        [p] = all_puzzles(session)
        assert p.id == pid and len(occurrences(session, pid)) == 2
        assert (p.game_id, p.played_move_uci) == (g2, "b2b3")

        # Re-analysis: the newer game's move was fine after all. Only that occurrence goes,
        # and the puzzle's display data falls back to the remaining (older) game.
        rows = blunder_rows()
        rows[10] = quiet(11, 60) | {"fen_before": FEN.format(2, 3)}
        set_analysis(session, g2, rows)
        session.commit()
    run(factory, g2, day(5))
    with factory() as session:
        [p] = all_puzzles(session)
        assert p.id == pid
        assert [o.game_id for o in occurrences(session, pid)] == [g1]
        assert (p.game_id, p.played_move_uci) == (g1, "a2a3")

        set_analysis(session, g1, [quiet(n) for n in range(1, 13)])
        session.commit()
    run(factory, g1, day(5))
    with factory() as session:
        assert all_puzzles(session) == []
        assert session.scalar(select(func.count()).select_from(PuzzleOccurrence)) == 0


def test_a_repeat_mistake_in_a_later_game_is_a_lapse_with_top_priority(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    g1 = add_game(factory, two_puzzle_rows(), ext="g1", played_day=1)
    run(factory, g1, day(1))
    with factory() as session:
        p11, p15 = all_puzzles(session)
    solve(factory, p15.id, day(2), "failed")  # due day 3
    solve(factory, p11.id, day(2))  # due day 4
    with factory() as session:
        before = session.get_one(PuzzleSrs, p11.id)
        assert (before.due, before.lapses) == (day(4), 0)

    # Day 3: I make the ply-11 mistake again (detected that evening).
    g2 = add_game(factory, two_puzzle_rows()[:12], ext="g2", played_day=3)
    run(factory, g2, day(3, 18))
    with factory() as session:
        srs = session.get_one(PuzzleSrs, p11.id)
        assert (srs.due, srs.lapses, srs.reps) == (day(3, 18), 1, 1)
        occ = occurrences(session, p11.id)
        assert [(o.game_id, o.caused_lapse, o.created_at) for o in occ] == [
            (g1, False, day(1)),
            (g2, True, day(3, 18)),
        ]
        rebuilt = rebuild_srs(session, p11.id)
        assert rebuilt is not None and (rebuilt.due, rebuilt.lapses) == (srs.due, srs.lapses)

        # Ahead of the puzzle that has been overdue since noon.
        sel = daily_session(session, 1, day(3, 18))
        assert (sel.kind, sel.puzzle.id) == ("review", p11.id)

    # Re-runs don't lapse it again.
    detect.run(factory)
    run(factory, g2, day(4))
    with factory() as session:
        assert session.get_one(PuzzleSrs, p11.id).lapses == 1

    # Once reviewed, the boost is gone: the most overdue review comes first again.
    solve(factory, p11.id, day(3, 19), "failed")
    with factory() as session:
        srs = session.get_one(PuzzleSrs, p11.id)
        assert srs.lapses == 2  # the repeat mistake and the failed review
        rebuilt = rebuild_srs(session, p11.id)
        assert rebuilt is not None
        assert (rebuilt.due, rebuilt.stability, rebuilt.reps, rebuilt.lapses) == (
            srs.due,
            srs.stability,
            srs.reps,
            2,
        )
        sel = daily_session(session, 1, day(3, 20))
        assert sel.puzzle.id == p15.id


def test_no_lapse_for_untrained_puzzles_or_older_games(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    g1 = add_game(factory, blunder_rows(), ext="g1", played_day=5)
    run(factory, g1, day(5))
    g2 = add_game(factory, blunder_rows(), ext="g2", played_day=6)
    run(factory, g2, day(6))  # never attempted: just another occurrence
    with factory() as session:
        [p] = all_puzzles(session)
        assert session.get(PuzzleSrs, p.id) is None
        assert [o.caused_lapse for o in occurrences(session, p.id)] == [False, False]
    solve(factory, p.id, day(7))
    # A backfilled game played before my first attempt is not a repeat mistake.
    g0 = add_game(factory, blunder_rows(), ext="g0", played_day=2)
    run(factory, g0, day(8))
    with factory() as session:
        [p] = all_puzzles(session)
        assert len(occurrences(session, p.id)) == 3
        assert not any(o.caused_lapse for o in occurrences(session, p.id))
        assert session.get_one(PuzzleSrs, p.id).lapses == 0
        assert p.game_id == g2  # still the most recent game


def test_new_puzzles_made_in_more_games_come_first(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    g1 = add_game(factory, two_puzzle_rows(), ext="g1", played_day=1)
    rows = two_puzzle_rows()
    rows[14] = row(15, 60, 10)  # an even bigger drop at ply 15...
    g1b = add_game(factory, rows, ext="g1b", played_day=2)
    # ...but the ply-11 mistake was made in three games.
    g2 = add_game(factory, two_puzzle_rows()[:12], ext="g2", played_day=3)
    for g in (g1, g1b, g2):
        run(factory, g, day(4))
    with factory() as session:
        p11, p15 = all_puzzles(session)
        assert (len(occurrences(session, p11.id)), len(occurrences(session, p15.id))) == (3, 2)
        assert daily_session(session, 1, day(4)).puzzle.id == p11.id


@pytest.fixture
def client(clean_db: Engine) -> TestClient:  # noqa: F811
    return make_client(clean_db)


def test_api_exposes_occurrences(
    client: TestClient,
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    g1 = add_game(factory, blunder_rows(), ext="aaaa0001", played_day=1)
    g2 = add_game(factory, blunder_rows(played="b2b3"), ext="bbbb0002", played_day=3)
    detect.run(factory)

    [item] = client.get("/api/puzzles").json()["items"]
    assert item["miss_count"] == 2
    assert [
        (o["game_id"], o["ply"], o["played_move_uci"], o["lichess_url"], o["caused_lapse"])
        for o in item["occurrences"]
    ] == [
        (g2, 11, "b2b3", "https://lichess.org/bbbb0002#11", False),
        (g1, 11, "a2a3", "https://lichess.org/aaaa0001#11", False),
    ]
    assert item["occurrences"][0]["opponent_name"] == "them"
    assert item["occurrences"][1]["played_at"].startswith("2026-12-01")
    assert (item["game_id"], item["played_move_san"]) == (g2, "san-b2b3")

    p = client.get("/api/train/next").json()["puzzle"]
    assert p["miss_count"] == 2 and p["occurrences"] == item["occurrences"]
