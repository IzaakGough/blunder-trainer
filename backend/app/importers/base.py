"""Source-agnostic game import interface.

Every source (Lichess now, Chess.com later) implements `GameImporter` and yields
`ImportedGame`s. Nothing source-specific crosses this boundary: the sync code and the
database only ever see these types.
"""

import io
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

import chess.pgn

Color = Literal["white", "black"]
Outcome = Literal["win", "loss", "draw"]
Speed = Literal["ultrabullet", "bullet", "blitz", "rapid", "classical", "correspondence"]

ALL_SPEEDS: tuple[Speed, ...] = (
    "ultrabullet",
    "bullet",
    "blitz",
    "rapid",
    "classical",
    "correspondence",
)


class ImporterError(Exception):
    """A source could not be fetched (network error, unknown user, rate limit...)."""


@dataclass(frozen=True)
class ImportFilters:
    """Which games to import. Only standard-variant games are ever imported."""

    speeds: frozenset[Speed] = frozenset({"blitz", "rapid", "classical"})
    rated: bool = True
    casual: bool = True

    def accepts(self, game: "ImportedGame") -> bool:
        if game.variant != "standard" or game.speed not in self.speeds:
            return False
        return self.rated if game.rated else self.casual


@dataclass(frozen=True)
class ImportedGame:
    source: str  # e.g. "lichess"; with external_id, the dedup key
    external_id: str
    url: str
    pgn: str
    played_at: datetime  # game start, timezone-aware UTC
    variant: str  # "standard" for normal chess
    speed: Speed
    rated: bool
    time_control: str  # "base+increment" in seconds, e.g. "180+2"; "-" if none
    base_seconds: int | None
    increment_seconds: int | None
    my_color: Color
    my_name: str
    opponent_name: str
    my_rating: int | None
    opponent_rating: int | None
    result: str  # PGN result: "1-0", "0-1", "1/2-1/2"
    outcome: Outcome  # from my point of view
    # clocks[i] = seconds left on the mover's clock right after ply i+1 (None if unknown)
    clocks: list[float | None] = field(default_factory=list)


class GameImporter(Protocol):
    source: str

    def fetch_games(
        self,
        username: str,
        *,
        filters: ImportFilters,
        since: datetime | None = None,
        until: datetime | None = None,
        max_games: int | None = None,
    ) -> Iterator[ImportedGame]:
        """Yield finished games of `username` started in [since, until], newest first,
        that pass `filters`, at most `max_games` of them."""
        ...


# --- helpers shared by importers (pure functions over PGN / time controls) ---


def parse_time_control(tc: str | None) -> tuple[int | None, int | None]:
    """'180+2' -> (180, 2); '-' / missing / malformed -> (None, None)."""
    if not tc or "+" not in tc:
        return None, None
    base, _, inc = tc.partition("+")
    try:
        return int(base), int(inc)
    except ValueError:
        return None, None


def speed_from_time_control(base: int | None, increment: int | None) -> Speed:
    """Lichess's speed buckets by estimated game duration (base + 40 * increment)."""
    if base is None or increment is None:
        return "correspondence"
    total = base + 40 * increment
    if total < 30:
        return "ultrabullet"
    if total < 180:
        return "bullet"
    if total < 480:
        return "blitz"
    if total < 1500:
        return "rapid"
    return "classical"


def outcome_for(result: str, color: Color) -> Outcome | None:
    """PGN result -> outcome for `color`; None for unfinished games ('*')."""
    if result == "1/2-1/2":
        return "draw"
    if result == "1-0":
        return "win" if color == "white" else "loss"
    if result == "0-1":
        return "win" if color == "black" else "loss"
    return None


def clocks_from_pgn(pgn: str) -> list[float | None]:
    """Per-ply clocks from `[%clk h:mm:ss]` comments (seconds left after each move)."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None:
        return []
    return [node.clock() for node in game.mainline()]
