from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """App settings, read from env vars and the repo-root `.env` (env vars win)."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://blunder:blunder@localhost:5432/blunder_trainer"
    cors_origins: list[str] = ["http://localhost:5173"]

    # Stockfish (analysis worker). STOCKFISH_PATH unset -> `stockfish` on PATH, then
    # a local `.stockfish/` folder at the repo root (see README).
    stockfish_path: str | None = None
    engine_depth: int = Field(default=18, ge=1, le=20)
    engine_multipv: int = Field(default=3, ge=1, le=5)
    engine_threads: int = Field(default=4, ge=1, le=64)
    engine_hash_mb: int = Field(default=256, ge=16, le=8192)

    # Sync: opening the app auto-syncs if the last sync is older than this.
    auto_sync_stale_minutes: float = Field(default=10, ge=0)
    # Games imported per Backfill click.
    backfill_batch_size: int = Field(default=200, ge=1, le=5000)

    # Postgres job queue (analysis_jobs).
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    # A running job whose heartbeat is older than this is presumed orphaned (worker crashed).
    job_lease_seconds: int = Field(default=300, ge=10)
    # Lease expiries before a job is marked failed instead of re-queued.
    job_max_attempts: int = Field(default=3, ge=1)

    # Automatic grading of trainer attempts (app/srs.py): a clean solve faster than
    # `grade_fast_ms` is Easy; a solve slower than `grade_slow_ms` is Hard.
    grade_fast_ms: int = Field(default=10_000, ge=0)
    grade_slow_ms: int = Field(default=60_000, ge=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
