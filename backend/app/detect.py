"""Re-run the puzzle detector over stored analysis (no engine needed).

python -m app.detect --all          # every analysed game
python -m app.detect --game 12 34   # specific games
"""

from __future__ import annotations

import argparse
import logging

from sqlalchemy.orm import Session, sessionmaker

from app.db import get_engine
from app.detector import DETECTOR_VERSION
from app.puzzles import analysed_game_ids, detect_for_game

log = logging.getLogger("app.detect")


def run(factory: sessionmaker[Session], game_ids: list[int] | None = None) -> dict[int, int]:
    """Detect puzzles for the given games (default: all analysed). Commits per game."""
    if game_ids is None:
        with factory() as session:
            game_ids = analysed_game_ids(session)
    found: dict[int, int] = {}
    for gid in game_ids:
        with factory() as session:
            found[gid] = detect_for_game(session, gid)
            session.commit()
    return found


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="every game with stored analysis")
    group.add_argument("--game", type=int, nargs="+", metavar="ID", help="specific game ids")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    found = run(factory, None if args.all else args.game)
    log.info(
        "detector v%s: %s puzzles from %s games", DETECTOR_VERSION, sum(found.values()), len(found)
    )


if __name__ == "__main__":
    main()
