"""Automatic grading and FSRS scheduling (pure; deterministic times)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.srs import Grade, grade_attempt, interval_days, lapse, replay, review

T0 = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)


def g(result: str, ms: int, alt: bool = False) -> Grade:
    return grade_attempt(result, ms, had_alternative=alt, fast_ms=10_000, slow_ms=60_000)


@pytest.mark.parametrize(
    ("result", "ms", "alt", "grade"),
    [
        ("failed", 3_000, False, Grade.AGAIN),
        ("revealed", 3_000, False, Grade.AGAIN),
        ("failed", 90_000, True, Grade.AGAIN),
        ("correct", 30_000, True, Grade.HARD),  # "also good" retry
        ("correct", 3_000, True, Grade.HARD),  # fast but not clean
        ("correct", 60_001, False, Grade.HARD),  # slow
        ("correct", 60_000, False, Grade.GOOD),
        ("correct", 10_000, False, Grade.GOOD),
        ("correct", 9_999, False, Grade.EASY),
        ("correct", 0, False, Grade.EASY),
    ],
)
def test_grading_rules(result: str, ms: int, alt: bool, grade: Grade) -> None:
    assert g(result, ms, alt) == grade


def test_thresholds_are_configurable() -> None:
    kw = {"had_alternative": False}
    assert grade_attempt("correct", 15_000, fast_ms=20_000, slow_ms=90_000, **kw) == Grade.EASY
    assert grade_attempt("correct", 15_000, fast_ms=5_000, slow_ms=12_000, **kw) == Grade.HARD


def run(grades: list[Grade]) -> list[float]:
    """Review each time the puzzle falls due; return the intervals (days)."""
    state, at, out = None, T0, []
    for grade in grades:
        state = review(state, grade, at)
        out.append(interval_days(state))
        at = state.due
    return out


def test_intervals_grow_on_success() -> None:
    ivals = run([Grade.GOOD] * 5)
    assert ivals[0] >= 1
    assert all(b > a for a, b in zip(ivals, ivals[1:], strict=False))
    assert ivals[-1] > 30


def test_easier_grades_give_longer_intervals() -> None:
    first = {grade: run([grade])[0] for grade in Grade}
    assert first[Grade.AGAIN] <= first[Grade.HARD] < first[Grade.GOOD] < first[Grade.EASY]


def test_failure_resets_the_interval_and_counts_a_lapse() -> None:
    state = None
    at = T0
    for _ in range(4):
        state = review(state, Grade.GOOD, at)
        at = state.due
    before = interval_days(state)
    assert before > 30
    failed = review(state, Grade.AGAIN, at)
    assert interval_days(failed) <= 5
    assert (failed.reps, failed.lapses) == (5, 1)
    assert failed.stability < state.stability


def test_failing_a_new_puzzle_is_not_a_lapse_and_returns_tomorrow() -> None:
    state = review(None, Grade.AGAIN, T0)
    assert state.due == T0 + timedelta(days=1)
    assert (state.reps, state.lapses, state.last_review) == (1, 0, T0)


def test_replay_is_deterministic() -> None:
    reviews = [(Grade.GOOD, T0), (Grade.AGAIN, T0 + timedelta(days=3)), (3, T0 + timedelta(5))]
    a, b = replay(reviews), replay(reviews)
    assert a == b
    assert a is not None and a.reps == 3 and a.lapses == 1
    assert replay([]) is None


def test_lapse_makes_it_due_now_and_counts() -> None:
    state = review(None, Grade.GOOD, T0)
    at = T0 + timedelta(hours=5)
    lapsed = lapse(state, at)
    assert (lapsed.due, lapsed.lapses, lapsed.reps) == (at, 1, 1)
    assert (lapsed.stability, lapsed.last_review) == (state.stability, T0)
    fresh = lapse(None, at)
    assert (fresh.due, fresh.lapses, fresh.reps, fresh.stability) == (at, 1, 0, None)
    # Already overdue: stays overdue.
    late = state.due + timedelta(days=3)
    assert lapse(state, late).due == state.due
    # A review after a lapse on a never-reviewed card works (FSRS initialises it).
    assert review(fresh, Grade.GOOD, at).reps == 1


def test_replay_merges_lapse_events_in_time_order() -> None:
    t1, t2, t3 = T0, T0 + timedelta(days=4), T0 + timedelta(days=5)
    state = review(None, Grade.GOOD, t1)
    state = lapse(state, t2)
    state = review(state, Grade.AGAIN, t3)
    # Reviews and lapses passed separately, unordered.
    assert replay([(Grade.AGAIN, t3), (Grade.GOOD, t1)], [t2]) == state
    assert state.lapses == 2  # the repeat mistake + the failed review
    # A lapse at the same instant as a review applies after it.
    assert replay([(Grade.GOOD, t1)], [t1]).due == t1
