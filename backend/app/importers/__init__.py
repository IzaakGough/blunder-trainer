from functools import lru_cache

from app.importers.base import (
    ALL_SPEEDS,
    GameImporter,
    ImportedGame,
    ImporterError,
    ImportFilters,
    Speed,
)
from app.importers.lichess import LichessImporter

__all__ = [
    "ALL_SPEEDS",
    "GameImporter",
    "ImportFilters",
    "ImportedGame",
    "ImporterError",
    "LichessImporter",
    "Speed",
    "get_importers",
]


@lru_cache
def get_importers() -> dict[str, GameImporter]:
    """Importers by source name (a FastAPI dependency; tests override it)."""
    return {"lichess": LichessImporter()}
