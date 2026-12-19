"""Verified multi-move lines (app/lines.py): line building with a scripted engine, and
storage / backfill / worker hook / API against Postgres (no real engine)."""

from __future__ import annotations

from collections.abc import Sequence

import chess
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app import lines
from app.engine import LineEval, PositionEval, terminal_eval
from app.lines import LINE_VERSION, LineConfig, backfill_one, build_line, generate_lines
from app.models import Puzzle, PuzzleAttempt
from app.puzzles import detect_for_game
from tests.conftest import make_client
from tests.detector_fixtures import START_FEN
from tests.fake_engine import FakeEngine
from tests.test_jobs import add_games, make_worker
from tests.test_puzzles import (  # noqa: F401  (fixtures)
    add_game,
    clean_db,
    factory,
    puzzles,
    set_analysis,
    two_puzzle_rows,
)

Script = dict[str, list[tuple[str, int | None, int | None]]]


def fen_after(fen: str, *moves: str) -> str:
    board = chess.Board(fen)
    for m in moves:
        board.push_uci(m)
    return board.fen()


class ScriptedEngine:
    """Answers from a {fen: [(uci, cp, mate), ...]} script (White-POV scores, best first)."""

    name = "Scripted 1"

    def __init__(self, script: Script):
        self.script = script
        self.calls: list[tuple[str, int | None]] = []

    def analyse(
        self,
        board: chess.Board,
        *,
        depth: int | None = None,
        multipv: int | None = None,
        root_moves: Sequence[chess.Move] | None = None,
    ) -> PositionEval:
        self.calls.append((board.fen(), multipv))
        if (done := terminal_eval(board)) is not None:
            return done
        entries = self.script[board.fen()][: multipv or 3]
        out = [
            LineEval(uci, board.san(chess.Move.from_uci(uci)), cp, mate, [uci])
            for uci, cp, mate in entries
        ]
        return PositionEval(cp=out[0].cp, mate=out[0].mate, depth=depth or 18, lines=out)

    def close(self) -> None:
        pass


def script(root: str, steps: list[tuple[tuple[str, ...], list[tuple]]]) -> Script:
    """Positions given as moves from `root`; entries `(uci, cp)` or `(uci, None, mate)`."""
    out: Script = {}
    for moves, entries in steps:
        out[fen_after(root, *moves)] = [(e[0], e[1], e[2] if len(e) > 2 else None) for e in entries]
    return out


def ucis(steps) -> list[str]:
    return [s.uci for s in steps]


# --- build_line (no DB) -----------------------------------------------------------------

# cp 800 ~ 95% win, 300 ~ 75%, 100 ~ 59%: 95 vs 75 is unique (gap 20) and 75 is "also winning".


def test_stops_at_first_non_unique_move_and_stores_alternatives() -> None:
    eng = ScriptedEngine(
        script(
            START_FEN,
            [
                ((), [("e2e4", 800), ("d2d4", 300), ("a2a3", 0)]),
                (("e2e4",), [("e7e5", 800)]),
                (("e2e4", "e7e5"), [("g1f3", 100), ("b1c3", 90)]),  # not unique
            ],
        )
    )
    steps = build_line(eng, START_FEN, "e2e4")
    assert ucis(steps) == ["e2e4"]  # the reply that led to the ambiguity is dropped too
    assert steps[0].san == "e4"
    assert steps[0].alternatives == ["d2d4"]  # a2a3 (50%) isn't winning
    # My moves are analysed with multipv >= 2, opponent replies with multipv 1.
    assert [mpv for _, mpv in eng.calls] == [4, 1, 4]


def test_first_move_is_always_kept_even_if_not_the_engines_choice() -> None:
    eng = ScriptedEngine(
        script(
            START_FEN,
            [
                ((), [("d2d4", 100), ("e2e4", 95)]),
                (("e2e4",), [("e7e5", 0)]),
                (("e2e4", "e7e5"), [("g1f3", 50), ("b1c3", 40)]),
            ],
        )
    )
    steps = build_line(eng, START_FEN, "e2e4")
    assert ucis(steps) == ["e2e4"]
    assert steps[0].alternatives == []  # d2d4 is only 59%


def test_unique_moves_continue_up_to_the_max_length() -> None:
    moves = ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6", "f3g5", "d7d5", "e4d5"]
    steps_script = [
        (tuple(moves[:i]), [(moves[i], 800), ("h2h3", 0)] if i % 2 == 0 else [(moves[i], 800)])
        for i in range(len(moves))
    ]
    eng = ScriptedEngine(script(START_FEN, steps_script))
    steps = build_line(eng, START_FEN, "e2e4")
    assert ucis(steps) == moves[:7]  # 4 of my moves, 3 replies
    assert [s.san for s in steps] == ["e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "Ng5"]
    assert all(s.alternatives == [] for s in steps)
    assert ucis(build_line(eng, START_FEN, "e2e4", LineConfig(max_my_moves=2))) == moves[:3]


def test_stops_once_material_is_cashed_in() -> None:
    fork = "r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1"  # Nc7+ forks king and rook
    eng = ScriptedEngine(
        script(
            fork,
            [
                ((), [("d5c7", 500), ("e1e2", -200)]),
                (("d5c7",), [("e8d7", 500)]),
                (("d5c7", "e8d7"), [("c7a8", 300), ("e1e2", -200)]),
                (("d5c7", "e8d7", "c7a8"), [("d7c8", 300)]),  # quiet reply, +500 material
                (("d5c7", "e8d7", "c7a8", "d7c8"), [("e1e2", 300), ("e1d1", 0)]),
            ],
        )
    )
    assert ucis(build_line(eng, fork, "d5c7")) == ["d5c7", "e8d7", "c7a8"]


def test_a_recapture_is_not_cashed_in_yet() -> None:
    fork = "r3k3/8/8/3N4/4b3/8/7P/4K3 w - - 0 1"  # the bishop can recapture on a8
    eng = ScriptedEngine(
        script(
            fork,
            [
                ((), [("d5c7", 500), ("e1e2", -500)]),
                (("d5c7",), [("e8d7", 500)]),
                (("d5c7", "e8d7"), [("c7a8", 300), ("e1e2", -500)]),
                (("d5c7", "e8d7", "c7a8"), [("e4a8", 300)]),  # capture: keep going
                (("d5c7", "e8d7", "c7a8", "e4a8"), [("e1e2", 300), ("e1d1", 0)]),
                (("d5c7", "e8d7", "c7a8", "e4a8", "e1e2"), [("a8b7", 300)]),  # quiet, +200
            ],
        )
    )
    assert ucis(build_line(eng, fork, "d5c7")) == ["d5c7", "e8d7", "c7a8", "e4a8", "e1e2"]


def test_stops_at_mate() -> None:
    back_rank = "r5k1/5ppp/8/8/8/8/3R1PPP/3R2K1 w - - 0 1"  # Rd8+ Rxd8 Rxd8#
    eng = ScriptedEngine(
        script(
            back_rank,
            [
                ((), [("d2d8", None, 2), ("h2h3", 0)]),
                (("d2d8",), [("a8d8", None, 1)]),
                (("d2d8", "a8d8"), [("d1d8", None, 1), ("h2h3", -500)]),
            ],
        )
    )
    steps = build_line(eng, back_rank, "d2d8")
    assert ucis(steps) == ["d2d8", "a8d8", "d1d8"]
    assert [s.san for s in steps] == ["Rd8+", "Rxd8", "Rxd8#"]
    assert len(eng.calls) == 3  # nothing analysed after the mate


def test_a_mating_line_is_unique_only_if_the_second_line_does_not_mate() -> None:
    base = [((), [("e2e4", 800), ("h2h3", 0)]), (("e2e4",), [("e7e5", 800)])]
    two_mates = ScriptedEngine(
        script(START_FEN, base + [(("e2e4", "e7e5"), [("g1f3", None, 3), ("f1c4", None, 4)])])
    )
    assert ucis(build_line(two_mates, START_FEN, "e2e4", LineConfig(max_my_moves=2))) == ["e2e4"]
    one_mate = ScriptedEngine(
        script(START_FEN, base + [(("e2e4", "e7e5"), [("g1f3", None, 3), ("f1c4", 900)])])
    )
    assert ucis(build_line(one_mate, START_FEN, "e2e4", LineConfig(max_my_moves=2))) == [
        "e2e4",
        "e7e5",
        "g1f3",
    ]


def test_works_from_blacks_point_of_view() -> None:
    root = fen_after(START_FEN, "e2e4")
    eng = ScriptedEngine(
        script(
            root,
            [
                ((), [("e7e5", -800), ("d7d5", -300), ("a7a6", 0)]),
                (("e7e5",), [("g1f3", -800)]),
                (("e7e5", "g1f3"), [("b8c6", -800), ("a7a6", 0)]),
                (("e7e5", "g1f3", "b8c6"), [("f1c4", -800)]),
                (("e7e5", "g1f3", "b8c6", "f1c4"), [("g8f6", -800), ("f8c5", -790)]),
            ],
        )
    )
    steps = build_line(eng, root, "e7e5")
    assert ucis(steps) == ["e7e5", "g1f3", "b8c6"]
    assert steps[0].alternatives == ["d7d5"]


# --- storage, backfill, worker, API (Postgres) -------------------------------------------


def detected_real_puzzles(factory: sessionmaker[Session]) -> tuple[int, list[int]]:  # noqa: F811
    """Detected puzzles, moved onto a real position (the fixtures' FENs are placeholders)."""
    gid = add_game(factory, two_puzzle_rows())
    with factory() as session:
        detect_for_game(session, gid)
        session.execute(update(Puzzle).values(fen=START_FEN, best_move_uci="e2e4"))
        session.commit()
        return gid, [p.id for p in puzzles(session, gid)]


def test_generate_lines_stores_lines_and_only_regenerates_when_needed(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    gid, ids = detected_real_puzzles(factory)
    engine = FakeEngine()
    assert lines.run(factory, engine) == 2
    with factory() as session:
        stored = puzzles(session, gid)
    assert [p.line_version for p in stored] == [LINE_VERSION] * 2
    # FakeEngine's lines are 10cp apart: never unique, so the line is just my first move.
    assert stored[0].line == [{"uci": "e2e4", "san": "e4", "alternatives": []}]

    assert lines.run(factory, engine) == 0  # backfill only touches missing/outdated lines
    with factory() as session:
        session.execute(update(Puzzle).where(Puzzle.id == ids[0]).values(line_version=0))
        session.commit()
    assert lines.run(factory, engine) == 1
    assert lines.run(factory, engine, force=True) == 2
    assert lines.run(factory, engine, game_ids=[gid + 1000], force=True) == 0


def test_backfill_command_main(
    factory: sessionmaker[Session],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gid, _ = detected_real_puzzles(factory)
    fake = FakeEngine()

    class Ctx:
        def __init__(self, config) -> None:
            pass

        def __enter__(self):
            return fake

        def __exit__(self, *exc) -> None:
            pass

    monkeypatch.setattr("app.engine.StockfishEngine", Ctx)
    monkeypatch.setattr("app.engine.EngineConfig.from_settings", staticmethod(lambda: None))
    monkeypatch.setattr("app.db.get_engine", lambda: factory.kw["bind"])
    lines.main(["--all"])
    with factory() as session:
        assert {p.line_version for p in puzzles(session, gid)} == {LINE_VERSION}


def test_unbuildable_line_falls_back_to_no_line(factory: sessionmaker[Session]) -> None:  # noqa: F811
    gid = add_game(factory, two_puzzle_rows())  # placeholder FENs: not a real position
    with factory() as session:
        detect_for_game(session, gid)
        session.commit()
        assert generate_lines(session, FakeEngine()) == 2
        assert [(p.line, p.line_version) for p in puzzles(session, gid)] == [
            (None, LINE_VERSION)
        ] * 2
        assert backfill_one(session, FakeEngine()) is None  # not retried


def test_backfill_one_takes_the_newest_puzzle_without_a_line(
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    gid, ids = detected_real_puzzles(factory)
    with factory() as session:
        assert backfill_one(session, FakeEngine()) == max(ids)
        assert backfill_one(session, FakeEngine()) == min(ids)
        assert backfill_one(session, FakeEngine()) is None


def test_detector_rerun_keeps_a_still_valid_line(factory: sessionmaker[Session]) -> None:  # noqa: F811
    gid = add_game(factory, two_puzzle_rows())
    with factory() as session:
        detect_for_game(session, gid)
        my_line = [{"uci": "e2e4", "san": "e4", "alternatives": []}]
        session.execute(update(Puzzle).values(line=my_line, line_version=LINE_VERSION))
        session.commit()

        detect_for_game(session, gid)  # same analysis: same fen and best move
        session.commit()
        assert [p.line for p in puzzles(session, gid)] == [my_line, my_line]

        rows = two_puzzle_rows()
        rows[14]["lines"][0]["move_uci"] = "g1f3"  # re-analysis found another best move
        set_analysis(session, gid, rows)
        detect_for_game(session, gid)
        session.commit()
        stored = puzzles(session, gid)
    assert (stored[0].line, stored[0].line_version) == (my_line, LINE_VERSION)
    assert (stored[1].best_move_uci, stored[1].line, stored[1].line_version) == (
        "g1f3",
        None,
        None,
    )


def test_worker_generates_lines_after_detection(
    factory: sessionmaker[Session],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [gid] = add_games(factory, 1)
    calls: list[list[int] | None] = []

    def spy(session: Session, engine, *, game_ids=None, should_stop=lambda: False, **kw) -> int:
        calls.append(game_ids)
        assert not should_stop()
        return 0

    monkeypatch.setattr("app.worker.generate_lines", spy)
    assert make_worker(factory, FakeEngine()).run_once()
    assert calls == [[gid]]


def test_line_failure_does_not_fail_the_job(
    factory: sessionmaker[Session],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [gid] = add_games(factory, 1)

    def boom(*args, **kwargs) -> int:
        raise RuntimeError("line bug")

    monkeypatch.setattr("app.worker.generate_lines", boom)
    assert make_worker(factory, FakeEngine()).run_once()
    with factory() as session:
        status = session.scalar(
            text("SELECT status FROM analysis_jobs WHERE game_id = :g"), {"g": gid}
        )
    assert status == "done"


def test_idle_worker_backfills_lines(factory: sessionmaker[Session]) -> None:  # noqa: F811
    _, ids = detected_real_puzzles(factory)
    worker = make_worker(factory, FakeEngine())
    assert not worker.run_once()  # no analysis jobs
    assert worker.backfill_one_line()
    assert worker.backfill_one_line()
    assert not worker.backfill_one_line()
    with factory() as session:
        versions = session.scalars(select(Puzzle.line_version).where(Puzzle.id.in_(ids))).all()
    assert versions == [LINE_VERSION] * 2


def test_api_serves_the_line_and_records_had_alternative(
    clean_db: Engine,  # noqa: F811
    factory: sessionmaker[Session],  # noqa: F811
) -> None:
    client: TestClient = make_client(clean_db)
    _, ids = detected_real_puzzles(factory)
    p = client.get("/api/train/next").json()["puzzle"]
    assert (p["line"], p["line_version"]) == (None, None)

    lines.run(factory, FakeEngine())
    p = client.get("/api/train/next").json()["puzzle"]
    assert p["line"] == [{"uci": "e2e4", "san": "e4", "alternatives": []}]
    assert p["line_version"] == LINE_VERSION
    listed = client.get("/api/puzzles").json()["items"][0]
    assert listed["line"] == p["line"]

    r = client.post(
        f"/api/puzzles/{p['id']}/attempts",
        json={"result": "correct", "time_taken_ms": 5, "had_alternative": True},
    )
    assert r.status_code == 201
    assert (r.json()["had_alternative"], r.json()["grade"]) == (True, "hard")
    r = client.post(
        f"/api/puzzles/{p['id']}/attempts", json={"result": "failed", "time_taken_ms": 5}
    )
    assert r.json()["had_alternative"] is False
    with factory() as session:
        stored = session.scalars(select(PuzzleAttempt.had_alternative).order_by(PuzzleAttempt.id))
        assert list(stored) == [True, False]
