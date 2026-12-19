"""Spaced repetition: automatic grading and FSRS scheduling (pure; no database).

A puzzle's schedule is a pure function of its attempts (grade + time, in order) and its
repeat-mistake lapses (a new occurrence in a later game, see app.puzzles), so it can always
be rebuilt with `replay`. Scheduling is deterministic: no fuzzing, and no
intra-day learning steps (everything is scheduled in whole days, which suits a daily
session: a failed puzzle comes back tomorrow, not in ten minutes).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import IntEnum
from typing import Protocol

from fsrs import Card, Rating, Scheduler, State


class Grade(IntEnum):
    """FSRS rating (same values as `fsrs.Rating`), stored on each attempt."""

    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


def grade_attempt(
    result: str,
    time_taken_ms: int,
    *,
    had_alternative: bool = False,
    fast_ms: int,
    slow_ms: int,
) -> Grade:
    """Automatic grade (no self-rating).

    failed / revealed -> Again; correct with an "also good" retry or slower than `slow_ms`
    -> Hard; correct and clean -> Good; clean and faster than `fast_ms` -> Easy.
    """
    if result != "correct":
        return Grade.AGAIN
    if had_alternative or time_taken_ms > slow_ms:
        return Grade.HARD
    if time_taken_ms < fast_ms:
        return Grade.EASY
    return Grade.GOOD


SCHEDULER = Scheduler(learning_steps=(), relearning_steps=(), enable_fuzzing=False)


@dataclass
class SrsState:
    """Mirror of the `puzzle_srs` row (see app.models.PuzzleSrs)."""

    state: int  # fsrs.State: 1 learning, 2 review, 3 relearning
    stability: float | None
    difficulty: float | None
    due: datetime
    last_review: datetime | None
    reps: int
    lapses: int


def review(prev: SrsState | None, grade: Grade, at: datetime) -> SrsState:
    """Apply one graded review at `at` (tz-aware). `prev` None = a new puzzle."""
    if prev is None:
        card = Card(card_id=0, due=at)
        reps = lapses = 0
    else:
        card = Card(
            card_id=0,
            state=State(prev.state),
            step=None if prev.state == State.Review else 0,
            stability=prev.stability,
            difficulty=prev.difficulty,
            due=prev.due,
            last_review=prev.last_review,
        )
        reps, lapses = prev.reps, prev.lapses
    card, _ = SCHEDULER.review_card(card, Rating(int(grade)), at)
    # A lapse = forgetting something already learned (not failing a brand-new puzzle).
    lapsed = grade == Grade.AGAIN and prev is not None
    return SrsState(
        state=int(card.state),
        stability=card.stability,
        difficulty=card.difficulty,
        due=card.due,
        last_review=card.last_review,
        reps=reps + 1,
        lapses=lapses + int(lapsed),
    )


def lapse(prev: SrsState | None, at: datetime) -> SrsState:
    """I made this mistake again in a game: due now (unless already overdue) and one more
    lapse.

    The memory model (state, stability, difficulty) is left to the next review, which then
    counts as an early review. `prev` None (never reviewed) starts a learning card.
    """
    if prev is None:
        return SrsState(int(State.Learning), None, None, at, None, 0, 1)
    return replace(prev, due=min(prev.due, at), lapses=prev.lapses + 1)


class PuzzleSrsLike(Protocol):
    due: datetime
    last_review: datetime | None


def replay(
    reviews: Iterable[tuple[Grade | int, datetime]], lapses: Iterable[datetime] = ()
) -> SrsState | None:
    """Rebuild a schedule from (grade, time) reviews and repeat-mistake lapse times.

    Events are applied in time order (a review before a lapse at the same instant).
    """
    events: list[tuple[datetime, int, Grade | None]] = [
        (at, 0, Grade(grade)) for grade, at in reviews
    ]
    events += [(at, 1, None) for at in lapses]
    events.sort(key=lambda e: (e[0], e[1]))
    state: SrsState | None = None
    for at, _, grade in events:
        state = lapse(state, at) if grade is None else review(state, grade, at)
    return state


def interval_days(state: SrsState | PuzzleSrsLike) -> float:
    """Days from the last review to the next due date."""
    if state.last_review is None:
        return 0.0
    return (state.due - state.last_review).total_seconds() / 86400
