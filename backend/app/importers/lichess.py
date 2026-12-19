"""Lichess importer: the public games export API, streamed as ndjson with PGN + clocks.

https://lichess.org/api#tag/Games/operation/apiGamesUser
"""

import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import chess.pgn
import httpx2 as httpx

from app.importers.base import (
    ALL_SPEEDS,
    Color,
    ImportedGame,
    ImporterError,
    ImportFilters,
    Speed,
    clocks_from_pgn,
    outcome_for,
)

LICHESS_URL = "https://lichess.org"
SOURCE = "lichess"

# Lichess perfType / speed names <-> ours.
_PERF_TYPES: dict[Speed, str] = {
    "ultrabullet": "ultraBullet",
    "bullet": "bullet",
    "blitz": "blitz",
    "rapid": "rapid",
    "classical": "classical",
    "correspondence": "correspondence",
}
_SPEEDS: dict[str, Speed] = {v: k for k, v in _PERF_TYPES.items()}
# Statuses of games that never really happened.
_SKIP_STATUSES = {"created", "started", "aborted", "noStart", "unknownFinish"}


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _player_name(player: dict[str, Any]) -> str:
    if user := player.get("user"):
        return user.get("name") or user.get("id") or "?"
    if level := player.get("aiLevel"):
        return f"Stockfish level {level}"
    return "Anonymous"


def normalise_game(data: dict[str, Any], username: str) -> ImportedGame | None:
    """One Lichess ndjson game (with `pgnInJson`) -> ImportedGame.

    Returns None for games that should never be imported (aborted, unfinished, not
    involving `username`, or missing a PGN).
    """
    if data.get("status") in _SKIP_STATUSES or not data.get("pgn"):
        return None
    players = data.get("players", {})
    white, black = players.get("white", {}), players.get("black", {})
    me = username.lower()
    color: Color
    if (white.get("user") or {}).get("id") == me:
        color, mine, theirs = "white", white, black
    elif (black.get("user") or {}).get("id") == me:
        color, mine, theirs = "black", black, white
    else:
        return None

    pgn: str = data["pgn"].strip() + "\n"
    headers = chess.pgn.read_headers(io.StringIO(pgn))
    result = headers.get("Result", "*") if headers else "*"
    outcome = outcome_for(result, color)
    if outcome is None:
        return None

    clock = data.get("clock")
    if clock:
        base, inc = int(clock["initial"]), int(clock["increment"])
        time_control = f"{base}+{inc}"
    else:
        base = inc = None
        time_control = "-"

    speed = _SPEEDS.get(data.get("speed", ""))
    if speed is None:
        return None

    return ImportedGame(
        source=SOURCE,
        external_id=data["id"],
        url=f"{LICHESS_URL}/{data['id']}" + ("/black" if color == "black" else ""),
        pgn=pgn,
        played_at=datetime.fromtimestamp(data["createdAt"] / 1000, tz=UTC),
        variant=data.get("variant", ""),
        speed=speed,
        rated=bool(data.get("rated")),
        time_control=time_control,
        base_seconds=base,
        increment_seconds=inc,
        my_color=color,
        my_name=_player_name(mine),
        opponent_name=_player_name(theirs),
        my_rating=mine.get("rating"),
        opponent_rating=theirs.get("rating"),
        result=result,
        outcome=outcome,
        clocks=clocks_from_pgn(pgn),
    )


class LichessImporter:
    source = SOURCE

    def __init__(self, client: httpx.Client | None = None, base_url: str = LICHESS_URL):
        self._client = client or httpx.Client(timeout=httpx.Timeout(30.0, read=60.0))
        self._base_url = base_url.rstrip("/")

    def build_params(
        self,
        filters: ImportFilters,
        since: datetime | None,
        until: datetime | None,
        max_games: int | None,
    ) -> dict[str, str]:
        speeds = [s for s in ALL_SPEEDS if s in filters.speeds]
        params = {
            "perfType": ",".join(_PERF_TYPES[s] for s in speeds),
            "pgnInJson": "true",
            "clocks": "true",
            "moves": "true",
            "tags": "true",
            "evals": "false",
            "opening": "false",
            "finished": "true",
            "ongoing": "false",
            "sort": "dateDesc",
        }
        if filters.rated != filters.casual:
            params["rated"] = "true" if filters.rated else "false"
        if since is not None:
            params["since"] = str(_ms(since))
        if until is not None:
            params["until"] = str(_ms(until))
        if max_games is not None:
            params["max"] = str(max_games)
        return params

    def fetch_games(
        self,
        username: str,
        *,
        filters: ImportFilters,
        since: datetime | None = None,
        until: datetime | None = None,
        max_games: int | None = None,
    ) -> Iterator[ImportedGame]:
        if not filters.speeds or not (filters.rated or filters.casual):
            return
        url = f"{self._base_url}/api/games/user/{username}"
        params = self.build_params(filters, since, until, max_games)
        yielded = 0
        try:
            with self._client.stream(
                "GET", url, params=params, headers={"Accept": "application/x-ndjson"}
            ) as resp:
                if resp.status_code == 404:
                    raise ImporterError(f"Lichess user '{username}' not found")
                if resp.status_code == 429:
                    raise ImporterError("Lichess rate limit hit; try again in a minute")
                if resp.status_code >= 400:
                    raise ImporterError(f"Lichess returned HTTP {resp.status_code}")
                for line in resp.iter_lines():
                    if not line.strip():
                        continue
                    game = normalise_game(json.loads(line), username)
                    if game is None or not filters.accepts(game):
                        continue
                    yield game
                    yielded += 1
                    if max_games is not None and yielded >= max_games:
                        return
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach Lichess: {exc}") from exc
