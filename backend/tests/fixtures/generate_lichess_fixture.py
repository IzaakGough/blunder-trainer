"""Regenerates lichess_games.ndjson: a synthetic response of the Lichess games export API
(`Accept: application/x-ndjson`, `pgnInJson=true&clocks=true`) in its documented format,
with fake usernames. Run from backend/: `uv run python tests/fixtures/generate_lichess_fixture.py`.
"""

import json
import random
from datetime import UTC, datetime
from pathlib import Path

import chess
import chess.pgn

ME = "Test_Player"  # display name; Lichess user id is the lowercase form
OUT = Path(__file__).with_name("lichess_games.ndjson")


def _clk(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _san_moves(moves: list[chess.Move]) -> str:
    board, out = chess.Board(), []
    for move in moves:
        out.append(board.san(move))
        board.push(move)
    return " ".join(out)


def make_game(spec: dict, rng: random.Random) -> dict:
    board = chess.Board()
    game = chess.pgn.Game()
    created = datetime.fromtimestamp(spec["createdAt"] / 1000, tz=UTC)
    white, black = spec["white"], spec["black"]
    perf = spec["speed"].capitalize() if spec["speed"] != "ultraBullet" else "UltraBullet"
    game.headers.update(
        {
            "Event": f"{'Rated' if spec['rated'] else 'Casual'} {perf.lower()} game",
            "Site": f"https://lichess.org/{spec['id']}",
            "Date": created.strftime("%Y.%m.%d"),
            "White": white.get("user", {}).get("name", "lichess AI level 3"),
            "Black": black.get("user", {}).get("name", "lichess AI level 3"),
            "Result": spec["result"],
            "GameId": spec["id"],
            "UTCDate": created.strftime("%Y.%m.%d"),
            "UTCTime": created.strftime("%H:%M:%S"),
            "Variant": "Chess960" if spec["variant"] == "chess960" else "Standard",
            "TimeControl": (
                f"{spec['clock']['initial']}+{spec['clock']['increment']}"
                if "clock" in spec
                else "-"
            ),
            "Termination": "Normal",
        }
    )
    for color in ("White", "Black"):
        if rating := spec[color.lower()].get("rating"):
            game.headers[f"{color}Elo"] = str(rating)
    clock = spec.get("clock")
    left = [clock["initial"], clock["initial"]] if clock else None
    clocks = []
    node = game
    for _ in range(spec["plies"]):
        moves = list(board.legal_moves)
        if not moves:
            break
        move = rng.choice(moves)
        board.push(move)
        node = node.add_variation(move)
        if left is not None:
            side = (board.ply() - 1) % 2
            left[side] = max(0, left[side] - rng.randint(1, 12) + clock["increment"])
            node.set_clock(left[side])
            clocks.append(left[side] * 100)
    pgn = game.accept(chess.pgn.StringExporter(headers=True, variations=False, comments=True))
    data = {
        "id": spec["id"],
        "rated": spec["rated"],
        "variant": spec["variant"],
        "speed": spec["speed"],
        "perf": spec["speed"] if spec["variant"] == "standard" else spec["variant"],
        "createdAt": spec["createdAt"],
        "lastMoveAt": spec["createdAt"] + 300_000,
        "status": spec["status"],
        "source": "pool",
        "players": {"white": white, "black": black},
        "moves": _san_moves(board.move_stack),
        "pgn": pgn + "\n\n\n",
    }
    if spec["result"] == "1-0":
        data["winner"] = "white"
    elif spec["result"] == "0-1":
        data["winner"] = "black"
    if clock:
        data["clock"] = {**clock, "totalTime": clock["initial"] + 40 * clock["increment"]}
        data["clocks"] = clocks
    return data


def me(rating: int) -> dict:
    return {"user": {"name": ME, "id": ME.lower()}, "rating": rating}


def opp(name: str, rating: int) -> dict:
    return {"user": {"name": name, "id": name.lower()}, "rating": rating}


T0 = 1797000000000  # 2026-12-11; games below are newest first, like the API (dateDesc)
SPECS = [
    # blitz, rated, I'm white and win
    dict(
        id="gBlitzW1",
        speed="blitz",
        variant="standard",
        rated=True,
        status="resign",
        createdAt=T0,
        clock={"initial": 180, "increment": 2},
        result="1-0",
        plies=41,
        white=me(1510),
        black=opp("Opponent_A", 1495),
    ),
    # rapid, casual, I'm black and lose
    dict(
        id="gRapidB2",
        speed="rapid",
        variant="standard",
        rated=False,
        status="mate",
        createdAt=T0 - 3_600_000,
        clock={"initial": 600, "increment": 5},
        result="1-0",
        plies=36,
        white=opp("Opponent_B", 1620),
        black=me(1600),
    ),
    # bullet: filtered out by default
    dict(
        id="gBullet3",
        speed="bullet",
        variant="standard",
        rated=True,
        status="outoftime",
        createdAt=T0 - 7_200_000,
        clock={"initial": 60, "increment": 0},
        result="0-1",
        plies=30,
        white=me(1400),
        black=opp("Opponent_C", 1410),
    ),
    # chess960: never imported
    dict(
        id="g960Bl04",
        speed="blitz",
        variant="chess960",
        rated=True,
        status="resign",
        createdAt=T0 - 10_800_000,
        clock={"initial": 180, "increment": 0},
        result="0-1",
        plies=20,
        white=opp("Opponent_D", 1500),
        black=me(1500),
    ),
    # aborted: never imported
    dict(
        id="gAbort05",
        speed="blitz",
        variant="standard",
        rated=True,
        status="aborted",
        createdAt=T0 - 14_400_000,
        clock={"initial": 180, "increment": 2},
        result="*",
        plies=1,
        white=me(1510),
        black=opp("Opponent_E", 1500),
    ),
    # classical draw vs the AI (no user), casual, I'm black
    dict(
        id="gClassi6",
        speed="classical",
        variant="standard",
        rated=False,
        status="draw",
        createdAt=T0 - 18_000_000,
        clock={"initial": 1800, "increment": 0},
        result="1/2-1/2",
        plies=60,
        white={"aiLevel": 3},
        black=me(1650),
    ),
    # correspondence (no clock): filtered out by default
    dict(
        id="gCorres7",
        speed="correspondence",
        variant="standard",
        rated=True,
        status="resign",
        createdAt=T0 - 21_600_000,
        result="1-0",
        plies=24,
        white=me(1500),
        black=opp("Opponent_F", 1500),
    ),
]


if __name__ == "__main__":
    rng = random.Random(2)
    with OUT.open("w", newline="\n") as f:
        for spec in SPECS:
            f.write(json.dumps(make_game(spec, rng)) + "\n")
    print(f"wrote {OUT}")
