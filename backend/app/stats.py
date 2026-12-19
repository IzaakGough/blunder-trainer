"""Stats page: is training actually reducing my mistakes?

Two kinds of numbers:

* **Game stats** come from the stored per-ply analysis, NOT from puzzles: a blunder is one
  of my plies whose win% drop vs the engine's best move is >= the detector's `min_drop`
  (`app.detector.is_blunder`, the same formula and threshold the puzzle detector uses, but
  without its puzzle-only filters). Only games whose analysis job is `done` count.
  Blunders per game are bucketed by the local (training-settings timezone) week the game was
  played in, Monday first, and broken down by game phase, speed and my colour.
* **Practice stats** come from puzzles / attempts / schedules. Reported (bad) puzzles are
  left out everywhere except the streak, which is about showing up to practise at all.
  Attempts from both the daily session and free practice (`mode`) count towards solved and
  accuracy, and towards the streak. "Learned" = retired (`app.training.learned_puzzles`).

Game phase of a ply (`game_phase`): **opening** = ply <= 20; otherwise **endgame** when
the position before my move has no queens, or at most 26 points of non-pawn material on
the board (both sides; N/B = 3, R = 5, Q = 9 - e.g. queen + bishop each); otherwise
**middlegame**.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.detector import DEFAULT_CONFIG, Ply, is_blunder
from app.models import (
    AnalysisJob,
    Game,
    PlyAnalysis,
    Puzzle,
    PuzzleAttempt,
    PuzzleOccurrence,
)
from app.training import _due_reviews, get_training_settings, learned_puzzles, local_day

Phase = Literal["opening", "middlegame", "endgame"]
PHASES: tuple[Phase, ...] = ("opening", "middlegame", "endgame")
OPENING_PLIES = 20
ENDGAME_MAX_MATERIAL = 26
PIECE_VALUES = {"n": 3, "b": 3, "r": 5, "q": 9}
SPEED_ORDER = ("bullet", "blitz", "rapid", "classical", "correspondence")
COLORS = ("white", "black")


def game_phase(ply: int, fen: str) -> Phase:
    """Phase of the position before ply `ply` (see the module docstring)."""
    if ply <= OPENING_PLIES:
        return "opening"
    board = fen.split(" ", 1)[0]
    if "/" not in board:  # not a FEN (shouldn't happen): can't judge material
        return "middlegame"
    pieces = [c.lower() for c in board if c.isalpha()]
    material = sum(PIECE_VALUES.get(c, 0) for c in pieces)
    if "q" not in pieces or material <= ENDGAME_MAX_MATERIAL:
        return "endgame"
    return "middlegame"


def week_start(at: datetime, zone: ZoneInfo) -> date:
    """Monday of the local week containing `at`."""
    d = at.astimezone(zone).date()
    return d - timedelta(days=d.weekday())


def _weeks(first: date, last: date) -> list[date]:
    return [first + timedelta(weeks=i) for i in range((last - first).days // 7 + 1)]


@dataclass
class Rate:
    """Blunders over a number of games (per game = blunders / games)."""

    key: str
    games: int = 0
    blunders: int = 0

    @property
    def per_game(self) -> float | None:
        return self.blunders / self.games if self.games else None


@dataclass
class WeekCount:
    week_start: date
    count: int


@dataclass
class GameStats:
    games_analysed: int
    blunders: int
    weekly: list[tuple[date, Rate]]  # every week from the first to the last analysed game
    by_phase: list[Rate]  # per game = blunders in that phase / all analysed games
    by_speed: list[Rate]
    by_color: list[Rate]
    blunder_threshold: float = field(default=DEFAULT_CONFIG.min_drop)


@dataclass
class PracticeStats:
    solved: int  # distinct puzzles solved (a correct attempt) at least once
    attempts: int
    correct: int  # attempts solved first try (result "correct")
    streak_days: int
    reviews_due: int  # due by the end of today (local)
    learned: int
    puzzles_total: int

    @property
    def accuracy(self) -> float | None:
        return self.correct / self.attempts if self.attempts else None


@dataclass
class Stats:
    timezone: str
    practice: PracticeStats
    games: GameStats
    repeat_mistakes: list[WeekCount]


# --- game stats (analysis) --------------------------------------------------------------


def game_stats(session: Session, user_id: int, zone: ZoneInfo) -> GameStats:
    games = session.execute(
        select(Game.id, Game.played_at, Game.speed, Game.my_color)
        .join(AnalysisJob, AnalysisJob.game_id == Game.id)
        .where(Game.user_id == user_id, AnalysisJob.status == "done")
    ).all()
    blunders: dict[int, dict[Phase, int]] = {g.id: dict.fromkeys(PHASES, 0) for g in games}
    plies = session.scalars(
        select(PlyAnalysis)
        .join(Game, Game.id == PlyAnalysis.game_id)
        .join(AnalysisJob, AnalysisJob.game_id == Game.id)
        .where(
            Game.user_id == user_id,
            AnalysisJob.status == "done",
            PlyAnalysis.color == Game.my_color,
        )
    )
    for row in plies:
        if is_blunder(Ply.from_row(row)):
            blunders[row.game_id][game_phase(row.ply, row.fen_before)] += 1

    weekly: dict[date, Rate] = {}
    phase = {p: Rate(p) for p in PHASES}
    speed: dict[str, Rate] = {}
    color = {c: Rate(c) for c in COLORS}
    for g in games:
        n = sum(blunders[g.id].values())
        for rate in (
            weekly.setdefault(week_start(g.played_at, zone), Rate("")),
            speed.setdefault(g.speed, Rate(g.speed)),
            color.setdefault(g.my_color, Rate(g.my_color)),
        ):
            rate.games += 1
            rate.blunders += n
        for p, count in blunders[g.id].items():
            phase[p].games += 1
            phase[p].blunders += count

    weeks = _weeks(min(weekly), max(weekly)) if weekly else []
    for w in weeks:
        weekly.setdefault(w, Rate(""))
    for w, r in weekly.items():
        r.key = w.isoformat()
    order = {s: i for i, s in enumerate(SPEED_ORDER)}
    return GameStats(
        games_analysed=len(games),
        blunders=sum(sum(b.values()) for b in blunders.values()),
        weekly=[(w, weekly[w]) for w in weeks],
        by_phase=list(phase.values()) if games else [],
        by_speed=sorted(speed.values(), key=lambda r: (order.get(r.key, len(order)), r.key)),
        by_color=[r for r in color.values() if r.games],
    )


# --- practice stats (puzzles) -----------------------------------------------------------


def _counted_attempts(user_id: int) -> list[ColumnElement[bool]]:
    """Attempts that count towards practice stats: on puzzles that aren't reported."""
    return [PuzzleAttempt.user_id == user_id, Puzzle.reported_at.is_(None)]


def streak_days(attempt_days: set[date], today: date) -> int:
    """Consecutive local days with an attempt, ending today - or yesterday, so the
    streak isn't shown as broken before today's session is done."""
    day = today if today in attempt_days else today - timedelta(days=1)
    n = 0
    while day in attempt_days:
        n += 1
        day -= timedelta(days=1)
    return n


def practice_stats(session: Session, user_id: int, zone: ZoneInfo, now: datetime) -> PracticeStats:
    counted = (
        select(PuzzleAttempt)
        .join(Puzzle, Puzzle.id == PuzzleAttempt.puzzle_id)
        .where(*_counted_attempts(user_id))
    ).subquery()
    attempts, correct, solved = session.execute(
        select(
            func.count(),
            func.count().filter(counted.c.result == "correct"),
            func.count(func.distinct(counted.c.puzzle_id)).filter(counted.c.result == "correct"),
        ).select_from(counted)
    ).one()

    local_date = func.date(func.timezone(zone.key, PuzzleAttempt.created_at))
    days = set(
        session.scalars(
            select(local_date).where(PuzzleAttempt.user_id == user_id).group_by(local_date)
        )
    )
    today = local_day(now, zone.key)
    reviews_due = session.scalar(
        select(func.count()).select_from(_due_reviews(user_id, today.end).subquery())
    )
    learned = session.scalar(select(func.count()).select_from(learned_puzzles(user_id).subquery()))
    # All my puzzles that aren't reported: in training or learned (retired).
    total = session.scalar(
        select(func.count())
        .select_from(Puzzle)
        .where(Puzzle.user_id == user_id, Puzzle.reported_at.is_(None))
    )
    return PracticeStats(
        solved=solved,
        attempts=attempts,
        correct=correct,
        streak_days=streak_days(days, now.astimezone(zone).date()),
        reviews_due=reviews_due or 0,
        learned=learned or 0,
        puzzles_total=total or 0,
    )


def repeat_mistakes(
    session: Session, user_id: int, zone: ZoneInfo, now: datetime
) -> list[WeekCount]:
    """Repeat mistakes (occurrences that lapsed a puzzle I'd already trained) per local week
    of the game they were made in, from the week training began to this week (zero-filled).
    Empty before the first attempt."""
    first_attempt = session.scalar(
        select(func.min(PuzzleAttempt.created_at)).where(PuzzleAttempt.user_id == user_id)
    )
    if first_attempt is None:
        return []
    played = session.scalars(
        select(Game.played_at)
        .select_from(PuzzleOccurrence)
        .join(Puzzle, Puzzle.id == PuzzleOccurrence.puzzle_id)
        .join(Game, Game.id == PuzzleOccurrence.game_id)
        .where(
            PuzzleOccurrence.user_id == user_id,
            PuzzleOccurrence.caused_lapse,
            Puzzle.reported_at.is_(None),
        )
    ).all()
    counts: dict[date, int] = {}
    for at in played:
        w = week_start(at, zone)
        counts[w] = counts.get(w, 0) + 1
    first = min([week_start(first_attempt, zone), *counts])
    last = max([week_start(now, zone), *counts])
    return [WeekCount(w, counts.get(w, 0)) for w in _weeks(first, last)]


def compute_stats(session: Session, user_id: int, now: datetime | None = None) -> Stats:
    now = now or datetime.now(UTC)
    tz = get_training_settings(session, user_id).timezone
    zone = ZoneInfo(tz)
    return Stats(
        timezone=tz,
        practice=practice_stats(session, user_id, zone, now),
        games=game_stats(session, user_id, zone),
        repeat_mistakes=repeat_mistakes(session, user_id, zone, now),
    )
