"""Postgres-backed analysis job queue (`analysis_jobs`).

Workers claim with `SELECT ... FOR UPDATE SKIP LOCKED`, so concurrent workers never get the
same job. A claimed job is `running` and owned by `worker_id`; the owner heartbeats while it
works. Running jobs whose heartbeat is older than the lease are presumed orphaned (crashed
worker) and go back to `pending`, or to `failed` once they've used `max_attempts`.
Every state change after claiming is guarded by (status = 'running', worker_id = me), so a
worker that lost its lease can't clobber a job someone else now owns.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AnalysisJob

STATUSES = ("pending", "running", "done", "failed")


@dataclass(frozen=True)
class ClaimedJob:
    id: int
    game_id: int
    user_id: int
    attempts: int


@dataclass(frozen=True)
class Progress:
    pending: int = 0
    running: int = 0
    done: int = 0
    failed: int = 0


def enqueue_analysis(session: Session, user_id: int, game_ids: Iterable[int]) -> int:
    """Queue one job per game (games already queued are skipped). Does not commit, so it
    can share the transaction that inserted the games. Returns the number queued."""
    rows = [
        {"user_id": user_id, "game_id": gid, "status": "pending", "attempts": 0} for gid in game_ids
    ]
    if not rows:
        return 0
    stmt = (
        insert(AnalysisJob)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["game_id"])
        .returning(AnalysisJob.id)
    )
    return len(session.scalars(stmt).all())


def recover_stale(session: Session, *, lease_seconds: int, max_attempts: int) -> int:
    """Re-queue (or fail, if out of attempts) running jobs whose heartbeat expired.
    Commits. Returns the number of jobs recovered."""
    result = session.execute(
        text(
            """
            UPDATE analysis_jobs SET
                status = CASE WHEN attempts >= :max THEN 'failed' ELSE 'pending' END,
                error = 'Worker stopped responding (lease expired) on attempt ' || attempts,
                finished_at = CASE WHEN attempts >= :max THEN now() ELSE NULL END,
                worker_id = NULL
            WHERE status = 'running'
              AND heartbeat_at < now() - make_interval(secs => :lease)
            """
        ),
        {"max": max_attempts, "lease": lease_seconds},
    )
    session.commit()
    return result.rowcount


def claim_next(
    session: Session, worker_id: str, *, lease_seconds: int, max_attempts: int
) -> ClaimedJob | None:
    """Recover stale jobs, then atomically claim the oldest pending job. Commits."""
    recover_stale(session, lease_seconds=lease_seconds, max_attempts=max_attempts)
    row = session.execute(
        text(
            """
            WITH next AS (
                SELECT id FROM analysis_jobs
                WHERE status = 'pending'
                ORDER BY id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE analysis_jobs j SET
                status = 'running',
                attempts = j.attempts + 1,
                worker_id = :worker,
                started_at = now(),
                heartbeat_at = now(),
                finished_at = NULL
            FROM next WHERE j.id = next.id
            RETURNING j.id, j.game_id, j.user_id, j.attempts
            """
        ),
        {"worker": worker_id},
    ).one_or_none()
    session.commit()
    return ClaimedJob(*row) if row else None


def _owned(job_id: int, worker_id: str):
    return update(AnalysisJob).where(
        AnalysisJob.id == job_id,
        AnalysisJob.status == "running",
        AnalysisJob.worker_id == worker_id,
    )


def heartbeat(session: Session, job_id: int, worker_id: str) -> bool:
    """Extend the lease. Commits. False if this worker no longer owns the job."""
    ok = session.execute(_owned(job_id, worker_id).values(heartbeat_at=func.now())).rowcount
    session.commit()
    return ok == 1


def mark_done(session: Session, job_id: int, worker_id: str, *, engine: str | None) -> bool:
    """Mark done. Does NOT commit: the caller commits it together with the stored analysis
    (and must roll back if this returns False, i.e. the lease was lost)."""
    stmt = _owned(job_id, worker_id).values(
        status="done", finished_at=func.now(), error=None, engine=engine, worker_id=None
    )
    return session.execute(stmt).rowcount == 1


def mark_failed(session: Session, job_id: int, worker_id: str, error: str) -> bool:
    """Record a failure. Commits."""
    stmt = _owned(job_id, worker_id).values(
        status="failed", finished_at=func.now(), error=error[:4000], worker_id=None
    )
    ok = session.execute(stmt).rowcount == 1
    session.commit()
    return ok


def release(session: Session, job_id: int, worker_id: str) -> bool:
    """Hand a job back unfinished (graceful shutdown); the attempt doesn't count. Commits."""
    stmt = _owned(job_id, worker_id).values(
        status="pending", attempts=AnalysisJob.attempts - 1, worker_id=None, heartbeat_at=None
    )
    ok = session.execute(stmt).rowcount == 1
    session.commit()
    return ok


def retry_failed(session: Session, user_id: int, game_ids: Iterable[int] | None = None) -> int:
    """Put failed jobs back in the queue with fresh attempts. Commits. Returns the count."""
    stmt = update(AnalysisJob).where(AnalysisJob.user_id == user_id, AnalysisJob.status == "failed")
    if game_ids is not None:
        stmt = stmt.where(AnalysisJob.game_id.in_(list(game_ids)))
    n = session.execute(
        stmt.values(status="pending", attempts=0, error=None, finished_at=None)
    ).rowcount
    session.commit()
    return n


def progress(session: Session, user_id: int) -> Progress:
    counts = dict(
        session.execute(
            select(AnalysisJob.status, func.count())
            .where(AnalysisJob.user_id == user_id)
            .group_by(AnalysisJob.status)
        ).all()
    )
    return Progress(**{s: counts.get(s, 0) for s in STATUSES})
