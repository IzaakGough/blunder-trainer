from datetime import datetime

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.db import Base

# Single-user for now: the baseline migration seeds this user, and everything
# defaults to it until real multi-user auth exists.
DEFAULT_USER_ID = 1


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    lichess_username: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserOwnedMixin:
    """Every user-data table carries `user_id` so multi-user is a later switch, not a rewrite."""

    @declared_attr
    def user_id(cls) -> Mapped[int]:  # noqa: N805
        return mapped_column(
            ForeignKey("users.id", ondelete="CASCADE"), index=True, default=DEFAULT_USER_ID
        )


class Game(UserOwnedMixin, Base):
    """An imported game, normalised by a source-agnostic `GameImporter`."""

    __tablename__ = "games"
    __table_args__ = (UniqueConstraint("user_id", "source", "external_id"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(255))
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    variant: Mapped[str] = mapped_column(String(32))
    speed: Mapped[str] = mapped_column(String(16))
    rated: Mapped[bool]
    time_control: Mapped[str] = mapped_column(String(32))
    base_seconds: Mapped[int | None]
    increment_seconds: Mapped[int | None]
    my_color: Mapped[str] = mapped_column(String(5))
    my_name: Mapped[str] = mapped_column(String(64))
    opponent_name: Mapped[str] = mapped_column(String(64))
    my_rating: Mapped[int | None]
    opponent_rating: Mapped[int | None]
    result: Mapped[str] = mapped_column(String(8))
    outcome: Mapped[str] = mapped_column(String(4))
    pgn: Mapped[str] = mapped_column(Text)
    # clocks[i] = seconds left on the mover's clock right after ply i+1 (NULL if unknown).
    clocks: Mapped[list[float | None]] = mapped_column(ARRAY(Float))
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ImportSettings(UserOwnedMixin, Base):
    """Per-user import filters. A missing row means the defaults below."""

    __tablename__ = "import_settings"
    __table_args__ = (UniqueConstraint("user_id"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    speeds: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    rated: Mapped[bool]
    casual: Mapped[bool]
    initial_days: Mapped[int]
    initial_max_games: Mapped[int]


class SyncState(UserOwnedMixin, Base):
    """Incremental-sync watermark per (user, source)."""

    __tablename__ = "sync_state"
    __table_args__ = (UniqueConstraint("user_id", "source"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    username: Mapped[str] = mapped_column(String(64))
    # Start time of the newest game seen; the next sync fetches only games after it.
    last_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnalysisJob(UserOwnedMixin, Base):
    """Postgres-backed job queue: one engine-analysis job per game (see app/queue.py).

    status: pending -> running -> done | failed. A running job whose `heartbeat_at` is
    older than the lease is presumed orphaned and is re-queued (or failed after
    `job_max_attempts`). Failed jobs can be retried (back to pending).
    """

    __tablename__ = "analysis_jobs"
    __table_args__ = (
        UniqueConstraint("game_id"),
        CheckConstraint(
            "status IN ('pending', 'running', 'done', 'failed')", name="analysis_jobs_status"
        ),
        Index("ix_analysis_jobs_status_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(8), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    engine: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlyAnalysis(UserOwnedMixin, Base):
    """Raw engine analysis of one ply (both sides), so detection can re-run without the engine.

    Evals are from White's POV (see app/engine.py): exactly one of `*_cp` / `*_mate` is set;
    `mate > 0` White mates, `mate < 0` Black mates, `mate == 0` the position is checkmate.
    `eval_before` = position before this move (= best line of `lines`); `eval_after` =
    position after it (= `eval_before` of ply + 1; for the last ply, the final position).
    `lines` = top-N multipv lines from the position before the move:
    `[{"move_uci", "move_san", "cp", "mate", "pv": [uci, ...]}, ...]`, best first.
    """

    __tablename__ = "ply_analyses"
    __table_args__ = (UniqueConstraint("game_id", "ply"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    # 1-based: ply 1 is White's first move.
    ply: Mapped[int]
    color: Mapped[str] = mapped_column(String(5))  # side that played this move
    fen_before: Mapped[str] = mapped_column(String(100))
    move_uci: Mapped[str] = mapped_column(String(5))
    move_san: Mapped[str] = mapped_column(String(10))
    eval_before_cp: Mapped[int | None]
    eval_before_mate: Mapped[int | None]
    eval_after_cp: Mapped[int | None]
    eval_after_mate: Mapped[int | None]
    depth: Mapped[int]  # depth reached for the position before the move
    lines: Mapped[list[dict]] = mapped_column(JSONB)
    # Mover's clock (seconds) just before this move; NULL if unknown.
    clock_before: Mapped[float | None] = mapped_column(Float)


class Puzzle(UserOwnedMixin, Base):
    """A puzzle found by the detector (app/detector.py) in my games: one per mistake.

    Deduplicated on `dedup_key` (normalised position + best move, app/dedup.py): the same
    mistake in several games is ONE puzzle with several `PuzzleOccurrence`s. Re-running the
    detector keeps ids stable (and so attempts / SRS state); a puzzle is deleted only when
    it has no occurrences left.

    The display fields (game_id, ply, fen, played move, win%, line, ...) are a copy of the
    detector output for the CANONICAL occurrence: the one from the most recently played game
    (the freshest instance of the mistake). Win% values are from my POV, 0..100.

    Reports (#12): `reported_at` set = I flagged it as a bad puzzle (optional short
    `report_reason`); it is hidden from every training queue (app.training._eligible) until
    restored (both cleared). Detector re-runs only refresh detector fields, so a report
    survives on puzzles that are still detected.
    """

    __tablename__ = "puzzles"
    __table_args__ = (
        UniqueConstraint("user_id", "dedup_key"),
        CheckConstraint("type IN ('blunder', 'missed_opportunity')", name="puzzles_type"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), index=True)
    ply: Mapped[int]  # my ply (1-based) whose position is the puzzle
    type: Mapped[str] = mapped_column(String(20))
    fen: Mapped[str] = mapped_column(String(100))  # position before my move; I am to move
    my_color: Mapped[str] = mapped_column(String(5))
    best_move_uci: Mapped[str] = mapped_column(String(5))
    best_move_san: Mapped[str] = mapped_column(String(10))
    best_line: Mapped[list[str]] = mapped_column(JSONB)  # engine PV (UCI), best move first
    played_move_uci: Mapped[str] = mapped_column(String(5))
    played_move_san: Mapped[str] = mapped_column(String(10))
    win_before: Mapped[float] = mapped_column(Float)
    win_after_played: Mapped[float] = mapped_column(Float)
    win_after_best: Mapped[float] = mapped_column(Float)
    prev_move_uci: Mapped[str | None] = mapped_column(String(5))  # opponent's move into it
    detector_version: Mapped[int]
    # Verified multi-move solution (app/lines.py), generated offline with the engine:
    # `[{"uci", "san", "alternatives": [uci, ...]}, ...]`, my move first, alternating with
    # the opponent's replies, always ending on my move. `alternatives` (my plies only) are
    # other moves that also clearly win there. NULL (with `line_version`) = not generated
    # yet; the solution is then just `best_move_uci`. A detector re-run keeps the line
    # while the puzzle's `fen` and `best_move_uci` are unchanged, else resets it to NULL.
    line: Mapped[list[dict] | None] = mapped_column(JSONB(none_as_null=True))
    line_version: Mapped[int | None]
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report_reason: Mapped[str | None] = mapped_column(String(500))
    dedup_key: Mapped[str] = mapped_column(String(120))  # app.dedup.dedup_key(fen, best move)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PuzzleOccurrence(UserOwnedMixin, Base):
    """One game (and ply) where I made a puzzle's mistake. Unique per (game, ply).

    `caused_lapse`: this occurrence was found in a game played after I first attempted the
    puzzle, so it made the puzzle due immediately and counted as an SRS lapse at
    `created_at` (a lapse event: app.srs.replay takes these times alongside attempts).
    Win% values are from my POV for this occurrence.
    """

    __tablename__ = "puzzle_occurrences"
    __table_args__ = (UniqueConstraint("game_id", "ply"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    puzzle_id: Mapped[int] = mapped_column(ForeignKey("puzzles.id", ondelete="CASCADE"), index=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    ply: Mapped[int]
    played_move_uci: Mapped[str] = mapped_column(String(5))
    played_move_san: Mapped[str] = mapped_column(String(10))
    win_before: Mapped[float] = mapped_column(Float)
    win_after_played: Mapped[float] = mapped_column(Float)
    win_after_best: Mapped[float] = mapped_column(Float)
    caused_lapse: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PuzzleAttempt(UserOwnedMixin, Base):
    """One attempt at a puzzle in the trainer: the history spaced repetition is built from.

    `result`: 'correct' (solved), 'failed' (wrong move) or 'revealed' (pressed
    "Show solution", which counts as a fail). `grade`: the automatic FSRS rating
    (app.srs.Grade, 1 Again .. 4 Easy). `mode`: 'session' (daily session: the schedule was
    updated with the grade) or 'practice' (free practice: stored for stats only, the
    schedule is untouched). Replaying session attempts' (grade, created_at) in order
    rebuilds `puzzle_srs` (app.training.replay_puzzle).
    ON DELETE CASCADE from puzzles: when a detector re-run stops producing a puzzle, its
    attempt history goes with it (ids are stable across re-runs, so puzzles that are still
    detected keep their history).
    """

    __tablename__ = "puzzle_attempts"
    __table_args__ = (
        CheckConstraint(
            "result IN ('correct', 'failed', 'revealed')", name="puzzle_attempts_result"
        ),
        CheckConstraint("time_taken_ms >= 0", name="puzzle_attempts_time_taken"),
        CheckConstraint("grade BETWEEN 1 AND 4", name="puzzle_attempts_grade"),
        CheckConstraint("mode IN ('session', 'practice')", name="puzzle_attempts_mode"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    puzzle_id: Mapped[int] = mapped_column(ForeignKey("puzzles.id", ondelete="CASCADE"), index=True)
    result: Mapped[str] = mapped_column(String(10))
    time_taken_ms: Mapped[int]
    grade: Mapped[int] = mapped_column(SmallInteger)
    # Played a stored "also winning" move at some step ("good, but there's a better one").
    had_alternative: Mapped[bool] = mapped_column(default=False, server_default="false")
    mode: Mapped[str] = mapped_column(String(10), default="session", server_default="session")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class PuzzleSrs(UserOwnedMixin, Base):
    """FSRS state of a puzzle I have attempted (no row = a new puzzle). See app/srs.py.

    Derived data: rebuildable from `puzzle_attempts` plus the repeat-mistake lapses
    recorded on `puzzle_occurrences.caused_lapse` (app.training.rebuild_srs). `state` is
    fsrs.State (1 learning, 2 review, 3 relearning); `due` is when it next enters the
    daily session; `lapses` counts Again grades after the first attempt.
    """

    __tablename__ = "puzzle_srs"
    __table_args__ = (Index("ix_puzzle_srs_user_due", "user_id", "due"),)

    puzzle_id: Mapped[int] = mapped_column(
        ForeignKey("puzzles.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[int] = mapped_column(SmallInteger)
    stability: Mapped[float | None] = mapped_column(Float)
    difficulty: Mapped[float | None] = mapped_column(Float)
    due: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_review: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reps: Mapped[int] = mapped_column(default=0)
    lapses: Mapped[int] = mapped_column(default=0)


class TrainingSettings(UserOwnedMixin, Base):
    """Per-user daily-session settings. A missing row means the defaults below."""

    __tablename__ = "training_settings"
    __table_args__ = (
        UniqueConstraint("user_id"),
        CheckConstraint("new_per_day >= 0", name="training_settings_new_per_day"),
        CheckConstraint("retire_after_days >= 1", name="training_settings_retire_after_days"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    # New (never-attempted) puzzles introduced per local day.
    new_per_day: Mapped[int] = mapped_column(default=10)
    # IANA zone that decides where "today" starts and ends.
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/London")
    # A puzzle whose current SRS interval exceeds this many days is retired ("learned"):
    # it leaves the daily session and free practice.
    retire_after_days: Mapped[int] = mapped_column(default=120, server_default="120")
