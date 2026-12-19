"""Analysis worker: claim job -> analyse game with Stockfish -> store -> mark done.

Run with `python -m app.worker` (the `worker` service in docker-compose). Several workers
can run at once; the queue (app/jobs.py) guarantees each job goes to one of them.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import traceback
import uuid
from collections.abc import Callable

import chess.engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import jobs
from app.analysis import analyse_game, store_analysis
from app.config import Settings, get_settings
from app.db import get_engine
from app.engine import Engine, EngineConfig, StockfishEngine
from app.lines import backfill_one, generate_lines
from app.models import Game
from app.puzzles import detect_for_game

log = logging.getLogger("app.worker")

HEARTBEAT_EVERY_SECONDS = 5.0


class Stopping(Exception):
    """Raised inside a job when the worker was asked to stop."""


class LeaseLost(Exception):
    """Another worker took over this job (our lease expired)."""


class Worker:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        engine_factory: Callable[[], Engine],
        settings: Settings | None = None,
        worker_id: str | None = None,
    ):
        self.session_factory = session_factory
        self.engine_factory = engine_factory
        self.settings = settings or get_settings()
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.stopping = False
        self._engine: Engine | None = None

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = self.engine_factory()
            log.info("engine started: %s", self._engine.name)
        return self._engine

    def close(self) -> None:
        if self._engine is not None:
            self._engine.close()
            self._engine = None

    def stop(self, *_: object) -> None:
        log.info("stop requested; finishing up")
        self.stopping = True

    def run_once(self) -> bool:
        """Claim and process one job. Returns False if the queue was empty."""
        s = self.settings
        with self.session_factory() as session:
            job = jobs.claim_next(
                session,
                self.worker_id,
                lease_seconds=s.job_lease_seconds,
                max_attempts=s.job_max_attempts,
            )
        if job is None:
            return False
        log.info("job %s: analysing game %s (attempt %s)", job.id, job.game_id, job.attempts)
        started = time.monotonic()
        try:
            engine = self.engine
            with self.session_factory() as session:
                game = session.get(Game, job.game_id)
                if game is None:
                    raise ValueError(f"game {job.game_id} not found")
                session.expunge(game)
            rows = analyse_game(game, engine, on_position=self._on_position(job.id))
            with self.session_factory() as session:
                store_analysis(session, job.game_id, rows)
                if not jobs.mark_done(session, job.id, self.worker_id, engine=engine.name):
                    raise LeaseLost
                session.commit()
            self._detect(job.game_id)
            self._lines(job.game_id)
        except Stopping:
            with self.session_factory() as session:
                jobs.release(session, job.id, self.worker_id)
            log.info("job %s released (shutting down)", job.id)
        except LeaseLost:
            log.warning("job %s: lease lost to another worker; result discarded", job.id)
        except Exception as exc:
            log.exception("job %s failed", job.id)
            if isinstance(exc, chess.engine.EngineError | chess.engine.EngineTerminatedError):
                self.close()  # restart the engine for the next job
            error = f"{type(exc).__name__}: {exc}\n" + traceback.format_exc(limit=5)
            with self.session_factory() as session:
                jobs.mark_failed(session, job.id, self.worker_id, error)
        else:
            log.info(
                "job %s done: %s plies in %.1fs", job.id, len(rows), time.monotonic() - started
            )
        return True

    def _detect(self, game_id: int) -> None:
        """Run the puzzle detector on freshly stored analysis. Separate transaction: a
        detector bug must not throw away the engine work (`python -m app.detect --all`
        re-runs it)."""
        try:
            with self.session_factory() as session:
                n = detect_for_game(session, game_id)
                session.commit()
            log.info("game %s: %s puzzles", game_id, n)
        except Exception:
            log.exception("game %s: puzzle detection failed", game_id)

    def _lines(self, game_id: int) -> None:
        """Build verified multi-move lines (app/lines.py) for the game's puzzles that lack a
        current one. Failures are logged, not fatal: `python -m app.lines --all` backfills."""
        try:
            with self.session_factory() as session:
                n = generate_lines(
                    session, self.engine, game_ids=[game_id], should_stop=lambda: self.stopping
                )
            log.info("game %s: %s puzzle lines generated", game_id, n)
        except Exception as exc:
            log.exception("game %s: puzzle line generation failed", game_id)
            if isinstance(exc, chess.engine.EngineError | chess.engine.EngineTerminatedError):
                self.close()

    def backfill_one_line(self) -> bool:
        """Generate the line of one puzzle that lacks a current one (e.g. detected before
        lines existed). Returns False if there was none, or on failure (logged)."""
        try:
            with self.session_factory() as session:
                if backfill_one(session, self.engine) is None:
                    return False
            return True
        except SQLAlchemyError:
            raise
        except Exception as exc:
            log.exception("puzzle line backfill failed")
            if isinstance(exc, chess.engine.EngineError | chess.engine.EngineTerminatedError):
                self.close()
            return False

    def _on_position(self, job_id: int) -> Callable[[int, int], None]:
        last = time.monotonic()

        def on_position(done: int, total: int) -> None:
            nonlocal last
            if self.stopping:
                raise Stopping
            if time.monotonic() - last >= HEARTBEAT_EVERY_SECONDS:
                last = time.monotonic()
                with self.session_factory() as session:
                    if not jobs.heartbeat(session, job_id, self.worker_id):
                        raise LeaseLost

        return on_position

    def run_forever(self) -> None:
        log.info("worker %s polling for jobs", self.worker_id)
        try:
            while not self.stopping:
                try:
                    if self.run_once():
                        continue
                    # Idle: backfill a line for an older puzzle (one per poll).
                    if self.backfill_one_line():
                        continue
                except SQLAlchemyError as exc:
                    # DB down or not migrated yet: wait and retry rather than crash.
                    log.warning("database error, retrying: %s", exc.__class__.__name__)
                time.sleep(self.settings.worker_poll_seconds)
        finally:
            self.close()


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = get_settings()
    config = EngineConfig.from_settings(settings)
    log.info(
        "stockfish=%s depth=%s multipv=%s threads=%s hash=%sMB",
        config.path,
        config.depth,
        config.multipv,
        config.threads,
        config.hash_mb,
    )
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    worker = Worker(factory, lambda: StockfishEngine(config), settings)
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run_forever()


if __name__ == "__main__":
    main()
