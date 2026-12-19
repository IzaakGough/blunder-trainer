"""Trainer: the daily session (which puzzle next) and recording graded attempts.

Daily session = every DUE review first (repeat mistakes I just made again in a game first,
then most overdue first), then up to `new_per_day` NEW puzzles (never attempted; mistakes
made in more games first, then most severe, then most recent game).
"Today" is the owner's local day in `TrainingSettings.timezone`.

All selection goes through `daily_session`; which puzzles may appear at all is decided by
`_eligible` (it hides reported puzzles; extend it to hide retired ones), the review order by
`_review_order` and the new-puzzle order by `_new_order`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Game,
    PlyAnalysis,
    Puzzle,
    PuzzleAttempt,
    PuzzleOccurrence,
    PuzzleSrs,
    TrainingSettings,
)
from app.srs import SrsState, grade_attempt, replay, review

DEFAULT_NEW_PER_DAY = 10
DEFAULT_TIMEZONE = "Europe/London"

SessionKind = Literal["review", "new"]


def get_training_settings(session: Session, user_id: int) -> TrainingSettings:
    """The user's training settings row, or an unsaved one holding the defaults."""
    row = session.scalar(select(TrainingSettings).where(TrainingSettings.user_id == user_id))
    return row or TrainingSettings(
        user_id=user_id, new_per_day=DEFAULT_NEW_PER_DAY, timezone=DEFAULT_TIMEZONE
    )


@dataclass(frozen=True)
class Day:
    """A local calendar day as a half-open UTC interval [start, end)."""

    start: datetime
    end: datetime


def local_day(now: datetime, tz: str, offset_days: int = 0) -> Day:
    """The local day containing `now` (shifted by `offset_days`), DST-aware."""
    zone = ZoneInfo(tz)
    date = now.astimezone(zone).date() + timedelta(days=offset_days)
    start = datetime.combine(date, time(), zone)
    end = datetime.combine(date + timedelta(days=1), time(), zone)
    return Day(start.astimezone(UTC), end.astimezone(UTC))


@dataclass(frozen=True)
class SessionProgress:
    reviews_done: int  # reviews (puzzles first seen before today) attempted today
    reviews_total: int  # reviews_done + reviews still due today
    new_done: int  # puzzles introduced (first attempted) today
    new_total: int  # new_done + new puzzles still to introduce today (cap: new_per_day)
    new_per_day: int
    due_tomorrow: int  # reviews due by the end of tomorrow (for "come back tomorrow")
    puzzles_total: int  # puzzles that can appear in sessions at all


@dataclass(frozen=True)
class Selection:
    puzzle: Puzzle | None  # None: today's session is done (or there are no puzzles)
    kind: SessionKind | None
    progress: SessionProgress


def _eligible(user_id: int) -> list[ColumnElement[bool]]:
    """Puzzles that may appear in training at all: mine, not reported as bad (#12).

    #10 (free practice) reuses this; add retired puzzles here."""
    return [Puzzle.user_id == user_id, Puzzle.reported_at.is_(None)]


def _pending_lapse() -> ColumnElement[bool]:
    """A repeat-mistake lapse (app.puzzles) that hasn't been reviewed since."""
    return exists().where(
        PuzzleOccurrence.puzzle_id == Puzzle.id,
        PuzzleOccurrence.caused_lapse,
        or_(PuzzleSrs.last_review.is_(None), PuzzleOccurrence.created_at > PuzzleSrs.last_review),
    )


def _review_order() -> list:
    """Order of due reviews: unreviewed repeat mistakes first, then most overdue first."""
    return [_pending_lapse().desc(), PuzzleSrs.due, Puzzle.id]


def _occurrence_count() -> ColumnElement[int]:
    return (
        select(func.count())
        .where(PuzzleOccurrence.puzzle_id == Puzzle.id)
        .correlate(Puzzle)
        .scalar_subquery()
    )


def _new_order() -> list:
    """Order of new puzzles: made in the most games first, then biggest win% drop, then
    the most recent game."""
    return [
        _occurrence_count().desc(),
        (Puzzle.win_before - Puzzle.win_after_played).desc(),
        Game.played_at.desc(),
        Game.id.desc(),
        Puzzle.ply,
    ]


def _due_reviews(user_id: int, before: datetime) -> Select:
    return (
        select(Puzzle)
        .join(PuzzleSrs, PuzzleSrs.puzzle_id == Puzzle.id)
        .where(*_eligible(user_id), PuzzleSrs.due < before)
    )


def _new_puzzles(user_id: int) -> Select:
    has_srs = exists().where(PuzzleSrs.puzzle_id == Puzzle.id)
    return select(Puzzle).join(Game, Game.id == Puzzle.game_id).where(*_eligible(user_id), ~has_srs)


def _count(session: Session, query: Select) -> int:
    return session.scalar(select(func.count()).select_from(query.subquery())) or 0


def _progress(
    session: Session, user_id: int, settings: TrainingSettings, today: Day, tomorrow: Day
) -> SessionProgress:
    first = (
        select(PuzzleAttempt.puzzle_id, func.min(PuzzleAttempt.created_at).label("first_at"))
        .where(PuzzleAttempt.user_id == user_id)
        .group_by(PuzzleAttempt.puzzle_id)
        .subquery()
    )
    new_done = (
        session.scalar(
            select(func.count()).where(
                first.c.first_at >= today.start, first.c.first_at < today.end
            )
        )
        or 0
    )
    reviews_done = (
        session.scalar(
            select(func.count(func.distinct(PuzzleAttempt.puzzle_id)))
            .join(first, first.c.puzzle_id == PuzzleAttempt.puzzle_id)
            .where(
                PuzzleAttempt.user_id == user_id,
                PuzzleAttempt.created_at >= today.start,
                PuzzleAttempt.created_at < today.end,
                first.c.first_at < today.start,
            )
        )
        or 0
    )
    due_now = _count(session, _due_reviews(user_id, today.end))
    new_left = min(max(settings.new_per_day - new_done, 0), _count(session, _new_puzzles(user_id)))
    return SessionProgress(
        reviews_done=reviews_done,
        reviews_total=reviews_done + due_now,
        new_done=new_done,
        new_total=new_done + new_left,
        new_per_day=settings.new_per_day,
        due_tomorrow=_count(session, _due_reviews(user_id, tomorrow.end)),
        puzzles_total=_count(session, select(Puzzle).where(*_eligible(user_id))),
    )


def daily_session(
    session: Session, user_id: int, now: datetime, exclude_id: int | None = None
) -> Selection:
    """Today's next puzzle and session progress.

    Due reviews (due before the end of today, local time) come first, then new puzzles
    while fewer than `new_per_day` were introduced today. `exclude_id` (the puzzle just
    shown) is skipped unless it is the only candidate left.
    """
    settings = get_training_settings(session, user_id)
    today = local_day(now, settings.timezone)
    tomorrow = local_day(now, settings.timezone, 1)
    progress = _progress(session, user_id, settings, today, tomorrow)

    candidates: list[tuple[SessionKind, Select]] = [
        ("review", _due_reviews(user_id, today.end).order_by(*_review_order()))
    ]
    if progress.new_done < progress.new_total:
        candidates.append(("new", _new_puzzles(user_id).order_by(*_new_order())))

    fallback: tuple[SessionKind, Puzzle] | None = None
    for kind, query in candidates:
        for puzzle in session.scalars(query.limit(2)):
            if puzzle.id != exclude_id:
                return Selection(puzzle, kind, progress)
            fallback = fallback or (kind, puzzle)
    if fallback:
        return Selection(fallback[1], fallback[0], progress)
    return Selection(None, None, progress)


def position_before_prev_move(session: Session, puzzle: Puzzle) -> str | None:
    """FEN before the opponent's last move (so the UI can animate it in).

    Derived from the stored analysis of the previous ply rather than stored on the puzzle;
    None if there is no previous ply (or its analysis is missing).
    """
    if puzzle.ply <= 1:
        return None
    return session.scalar(
        select(PlyAnalysis.fen_before).where(
            and_(PlyAnalysis.game_id == puzzle.game_id, PlyAnalysis.ply == puzzle.ply - 1)
        )
    )


def _to_state(row: PuzzleSrs) -> SrsState:
    return SrsState(
        state=row.state,
        stability=row.stability,
        difficulty=row.difficulty,
        due=row.due,
        last_review=row.last_review,
        reps=row.reps,
        lapses=row.lapses,
    )


def record_attempt(
    session: Session,
    puzzle: Puzzle,
    result: str,
    time_taken_ms: int,
    *,
    had_alternative: bool = False,
    now: datetime | None = None,
) -> tuple[PuzzleAttempt, PuzzleSrs]:
    """Grade and store one attempt, then reschedule the puzzle with FSRS. Does not commit."""
    now = now or datetime.now(UTC)
    cfg = get_settings()
    grade = grade_attempt(
        result,
        time_taken_ms,
        had_alternative=had_alternative,
        fast_ms=cfg.grade_fast_ms,
        slow_ms=cfg.grade_slow_ms,
    )
    attempt = PuzzleAttempt(
        user_id=puzzle.user_id,
        puzzle_id=puzzle.id,
        result=result,
        time_taken_ms=time_taken_ms,
        grade=int(grade),
        had_alternative=had_alternative,
        created_at=now,
    )
    session.add(attempt)
    row = update_srs(session, puzzle, lambda prev: review(prev, grade, now))
    session.flush()
    return attempt, row


def update_srs(
    session: Session, puzzle: Puzzle, step: Callable[[SrsState | None], SrsState]
) -> PuzzleSrs:
    """Apply one schedule event (`step(previous state or None)`) to the puzzle's SRS row,
    creating it if needed. Does not flush."""
    row = session.get(PuzzleSrs, puzzle.id)
    new = step(_to_state(row) if row else None)
    if row is None:
        row = PuzzleSrs(puzzle_id=puzzle.id, user_id=puzzle.user_id)
        session.add(row)
    row.state = new.state
    row.stability = new.stability
    row.difficulty = new.difficulty
    row.due = new.due
    row.last_review = new.last_review
    row.reps = new.reps
    row.lapses = new.lapses
    return row


def rebuild_srs(session: Session, puzzle_id: int) -> SrsState | None:
    """The puzzle's schedule replayed from its attempts and repeat-mistake lapses."""
    reviews = session.execute(
        select(PuzzleAttempt.grade, PuzzleAttempt.created_at)
        .where(PuzzleAttempt.puzzle_id == puzzle_id)
        .order_by(PuzzleAttempt.created_at, PuzzleAttempt.id)
    ).all()
    lapses = session.scalars(
        select(PuzzleOccurrence.created_at).where(
            PuzzleOccurrence.puzzle_id == puzzle_id, PuzzleOccurrence.caused_lapse
        )
    ).all()
    return replay([(g, at) for g, at in reviews], lapses)
