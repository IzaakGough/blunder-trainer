"""Trainer: the daily session (which puzzle next) and recording graded attempts.

Daily session = every DUE review first (repeat mistakes I just made again in a game first,
then most overdue first), then up to `new_per_day` NEW puzzles (never attempted; mistakes
made in more games first, then most severe, then most recent game).
"Today" is the owner's local day in `TrainingSettings.timezone`.

Free practice (`practice_puzzle`) serves any eligible puzzle, weighted towards weak ones;
its attempts are stored with `mode = 'practice'` and never touch the schedule (nor count as
introducing a new puzzle, nor as a review done today, nor feed `rebuild_srs`).

Retirement: a puzzle whose current SRS interval exceeds `retire_after_days` is "learned" and
leaves both the daily session and free practice (computed from `puzzle_srs`, no flag).

All selection goes through `daily_session` / `practice_puzzle`; which puzzles may appear at
all is decided by `_eligible` (mine, not reported, not retired), the review order by
`_review_order` and the new-puzzle order by `_new_order`.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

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
DEFAULT_RETIRE_AFTER_DAYS = 120

SessionKind = Literal["review", "new", "practice"]
AttemptMode = Literal["session", "practice"]


def get_training_settings(session: Session, user_id: int) -> TrainingSettings:
    """The user's training settings row, or an unsaved one holding the defaults."""
    row = session.scalar(select(TrainingSettings).where(TrainingSettings.user_id == user_id))
    return row or TrainingSettings(
        user_id=user_id,
        new_per_day=DEFAULT_NEW_PER_DAY,
        timezone=DEFAULT_TIMEZONE,
        retire_after_days=DEFAULT_RETIRE_AFTER_DAYS,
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
    puzzles_total: int  # puzzles that can appear in sessions at all (not reported/retired)
    learned: int  # retired puzzles: interval past `retire_after_days`


@dataclass(frozen=True)
class Selection:
    puzzle: Puzzle | None  # None: today's session is done (or there are no puzzles)
    kind: SessionKind | None
    progress: SessionProgress


def _retire_after_days(user_id: int) -> ColumnElement[int]:
    """The user's retirement threshold (days) as a SQL expression (default if no settings)."""
    return func.coalesce(
        select(TrainingSettings.retire_after_days)
        .where(TrainingSettings.user_id == user_id)
        .scalar_subquery(),
        DEFAULT_RETIRE_AFTER_DAYS,
    )


def _retired(user_id: int) -> ColumnElement[bool]:
    """The puzzle is retired ("learned"): its current interval (due - last review, i.e.
    app.srs.interval_days) exceeds the user's `retire_after_days`."""
    srs = aliased(PuzzleSrs)  # not auto-correlated with a PuzzleSrs join in the outer query
    return exists().where(
        srs.puzzle_id == Puzzle.id,
        srs.last_review.is_not(None),
        func.extract("epoch", srs.due - srs.last_review) > _retire_after_days(user_id) * 86400,
    )


def _eligible(user_id: int) -> list[ColumnElement[bool]]:
    """Puzzles that may appear in training at all (daily session and free practice):
    mine, not reported as bad (#12), not retired (#10)."""
    return [Puzzle.user_id == user_id, Puzzle.reported_at.is_(None), ~_retired(user_id)]


def learned_puzzles(user_id: int) -> Select:
    """Retired ("learned") puzzles: not reported, interval past the threshold."""
    return select(Puzzle).where(
        Puzzle.user_id == user_id, Puzzle.reported_at.is_(None), _retired(user_id)
    )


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
        .where(PuzzleAttempt.user_id == user_id, PuzzleAttempt.mode == "session")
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
                PuzzleAttempt.mode == "session",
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
        learned=_count(session, learned_puzzles(user_id)),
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


# --- Free practice -----------------------------------------------------------------------

# A fail (any mode) this recent makes a puzzle "weak" for practice.
RECENT_FAIL_DAYS = 30


@dataclass(frozen=True)
class PracticeCandidate:
    puzzle_id: int
    attempted: bool  # has a daily-session schedule (puzzle_srs row)
    lapses: int
    recent_fails: int  # failed/revealed attempts (any mode) in the last RECENT_FAIL_DAYS


def practice_weight(c: PracticeCandidate) -> float:
    """Relative chance of serving a puzzle in free practice: every eligible puzzle can come
    up (the "random" part), but weak ones (recent fails, many lapses) much more often."""
    w = 1.0
    if c.attempted:
        w += 1.0
    w += 2.0 * min(c.lapses, 5)
    w += 3.0 * min(c.recent_fails, 3)
    return w


def practice_candidates(session: Session, user_id: int, now: datetime) -> list[PracticeCandidate]:
    """Every eligible puzzle with its weakness signals (also usable for stats)."""
    fails = (
        select(PuzzleAttempt.puzzle_id, func.count().label("n"))
        .where(
            PuzzleAttempt.user_id == user_id,
            PuzzleAttempt.result != "correct",
            PuzzleAttempt.created_at >= now - timedelta(days=RECENT_FAIL_DAYS),
        )
        .group_by(PuzzleAttempt.puzzle_id)
        .subquery()
    )
    rows = session.execute(
        select(Puzzle.id, PuzzleSrs.puzzle_id, PuzzleSrs.lapses, fails.c.n)
        .outerjoin(PuzzleSrs, PuzzleSrs.puzzle_id == Puzzle.id)
        .outerjoin(fails, fails.c.puzzle_id == Puzzle.id)
        .where(*_eligible(user_id))
        .order_by(Puzzle.id)
    ).all()
    return [
        PracticeCandidate(pid, srs_id is not None, lapses or 0, n or 0)
        for pid, srs_id, lapses, n in rows
    ]


def pick_practice(
    candidates: Iterable[PracticeCandidate],
    exclude_id: int | None = None,
    rng: random.Random | None = None,
) -> int | None:
    """Weighted random pick; never `exclude_id` (the one just shown) unless it's the only one."""
    pool = list(candidates)
    if not pool:
        return None
    others = [c for c in pool if c.puzzle_id != exclude_id] or pool
    (chosen,) = (rng or random).choices(others, weights=[practice_weight(c) for c in others])
    return chosen.puzzle_id


def practice_puzzle(
    session: Session,
    user_id: int,
    now: datetime,
    exclude_id: int | None = None,
    rng: random.Random | None = None,
) -> Selection:
    """A free-practice puzzle (independent of the daily session) plus today's progress."""
    settings = get_training_settings(session, user_id)
    progress = _progress(
        session,
        user_id,
        settings,
        local_day(now, settings.timezone),
        local_day(now, settings.timezone, 1),
    )
    pid = pick_practice(practice_candidates(session, user_id, now), exclude_id, rng)
    if pid is None:
        return Selection(None, None, progress)
    return Selection(session.get_one(Puzzle, pid), "practice", progress)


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
    mode: AttemptMode = "session",
    now: datetime | None = None,
) -> tuple[PuzzleAttempt, PuzzleSrs | None]:
    """Grade and store one attempt, then (daily session only) reschedule the puzzle with
    FSRS. A 'practice' attempt is stored for stats and leaves the schedule alone; the
    returned SRS row is the unchanged one (None if never scheduled). Does not commit."""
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
        mode=mode,
        created_at=now,
    )
    session.add(attempt)
    if mode == "practice":
        session.flush()
        return attempt, session.get(PuzzleSrs, puzzle.id)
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
    """The puzzle's schedule replayed from its daily-session attempts (practice ignored)
    and repeat-mistake lapses."""
    reviews = session.execute(
        select(PuzzleAttempt.grade, PuzzleAttempt.created_at)
        .where(PuzzleAttempt.puzzle_id == puzzle_id, PuzzleAttempt.mode == "session")
        .order_by(PuzzleAttempt.created_at, PuzzleAttempt.id)
    ).all()
    lapses = session.scalars(
        select(PuzzleOccurrence.created_at).where(
            PuzzleOccurrence.puzzle_id == puzzle_id, PuzzleOccurrence.caused_lapse
        )
    ).all()
    return replay([(g, at) for g, at in reviews], lapses)
