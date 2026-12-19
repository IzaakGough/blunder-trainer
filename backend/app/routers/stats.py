from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import DEFAULT_USER_ID
from app.stats import Rate, compute_stats

router = APIRouter(prefix="/api", tags=["stats"])


class PracticeStatsOut(BaseModel):
    solved: int  # distinct puzzles solved at least once
    attempts: int
    correct: int  # attempts solved first try (session + practice)
    accuracy: float | None  # correct / attempts (0..1); None without attempts
    streak_days: int  # consecutive local days with >= 1 attempt (to today or yesterday)
    reviews_due: int  # due by the end of today (local)
    learned: int  # retired: interval past `retire_after_days`
    puzzles_total: int  # all my puzzles that are not reported (incl. learned)


class BlunderRate(BaseModel):
    key: str  # phase / speed / colour, or the week's Monday (ISO date) for weekly rows
    games: int  # analysed games in the bucket
    blunders: int
    per_game: float | None  # blunders / games; None for a week without games


class WeekBlunders(BlunderRate):
    week_start: date


class GameStatsOut(BaseModel):
    games_analysed: int
    blunders: int
    blunder_threshold: float  # win% drop vs best that counts as a blunder (detector's)
    weekly: list[WeekBlunders]
    by_phase: list[BlunderRate]  # per game = blunders in the phase / all analysed games
    by_speed: list[BlunderRate]
    by_color: list[BlunderRate]


class WeekCountOut(BaseModel):
    week_start: date
    count: int


class StatsOut(BaseModel):
    timezone: str  # weeks/days are local to this timezone; weeks start on Monday
    practice: PracticeStatsOut
    games: GameStatsOut
    repeat_mistakes: list[WeekCountOut]  # per week since training began


def _rate(r: Rate) -> BlunderRate:
    return BlunderRate(key=r.key, games=r.games, blunders=r.blunders, per_game=r.per_game)


@router.get("/stats", response_model=StatsOut, name="getStats")
def get_stats(session: Annotated[Session, Depends(get_db)]) -> StatsOut:
    """Practice stats, blunders per game over time (from game analysis) and breakdowns,
    and repeat mistakes per week."""
    s = compute_stats(session, DEFAULT_USER_ID)
    p, g = s.practice, s.games
    return StatsOut(
        timezone=s.timezone,
        practice=PracticeStatsOut(
            solved=p.solved,
            attempts=p.attempts,
            correct=p.correct,
            accuracy=p.accuracy,
            streak_days=p.streak_days,
            reviews_due=p.reviews_due,
            learned=p.learned,
            puzzles_total=p.puzzles_total,
        ),
        games=GameStatsOut(
            games_analysed=g.games_analysed,
            blunders=g.blunders,
            blunder_threshold=g.blunder_threshold,
            weekly=[WeekBlunders(week_start=w, **_rate(r).model_dump()) for w, r in g.weekly],
            by_phase=[_rate(r) for r in g.by_phase],
            by_speed=[_rate(r) for r in g.by_speed],
            by_color=[_rate(r) for r in g.by_color],
        ),
        repeat_mistakes=[
            WeekCountOut(week_start=w.week_start, count=w.count) for w in s.repeat_mistakes
        ],
    )
