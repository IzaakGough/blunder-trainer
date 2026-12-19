"""Small reusable UCI engine wrapper (Stockfish via python-chess).

Used by the analysis worker (#3) and offline line verification (#7).

Eval convention (everything returned here, and everything stored from it):
  * scores are from **White's point of view**;
  * `cp` (centipawns) and `mate` are mutually exclusive: exactly one is set;
  * `mate > 0`: White mates in `mate` moves; `mate < 0`: Black mates in `-mate` moves;
  * `mate == 0`: the position is checkmate (the side to move is mated). Only terminal
    positions produce it; `PositionEval.lines` is then empty.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import chess
import chess.engine

from app.config import REPO_ROOT, Settings, get_settings


class EngineNotFoundError(RuntimeError):
    """No Stockfish binary could be located."""


@dataclass(frozen=True)
class EngineConfig:
    path: str
    depth: int = 18
    multipv: int = 3
    threads: int = 4
    hash_mb: int = 256

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> EngineConfig:
        s = settings or get_settings()
        path = find_stockfish(s.stockfish_path)
        if path is None:
            raise EngineNotFoundError(
                "Stockfish not found: set STOCKFISH_PATH, put `stockfish` on PATH, "
                "or unpack it into .stockfish/ at the repo root"
            )
        return cls(
            path=path,
            depth=s.engine_depth,
            multipv=s.engine_multipv,
            threads=s.engine_threads,
            hash_mb=s.engine_hash_mb,
        )


def find_stockfish(explicit: str | None = None) -> str | None:
    """`explicit` (if given), else `stockfish` on PATH, else a binary under `.stockfish/`."""
    if explicit:
        return explicit if Path(explicit).is_file() or shutil.which(explicit) else None
    if found := shutil.which("stockfish"):
        return found
    local = REPO_ROOT / ".stockfish"
    if local.is_dir():
        for p in sorted(local.rglob("stockfish*")):
            if p.is_file() and _is_native_binary(p):
                return str(p)
    return None


def _is_native_binary(p: Path) -> bool:
    if os.name == "nt":
        return p.suffix == ".exe"
    return p.suffix == "" and os.access(p, os.X_OK)


@dataclass(frozen=True)
class LineEval:
    """One multipv line: first move + score (White POV) + principal variation (UCI)."""

    move_uci: str
    move_san: str
    cp: int | None
    mate: int | None
    pv: list[str]

    def to_json(self) -> dict:
        return {
            "move_uci": self.move_uci,
            "move_san": self.move_san,
            "cp": self.cp,
            "mate": self.mate,
            "pv": list(self.pv),
        }


@dataclass(frozen=True)
class PositionEval:
    """Engine verdict on a position. `cp`/`mate` are the best line's score (White POV)."""

    cp: int | None
    mate: int | None
    depth: int
    lines: list[LineEval] = field(default_factory=list)


class Engine(Protocol):
    """What the analysis code needs from an engine; tests substitute a fake."""

    name: str

    def analyse(
        self,
        board: chess.Board,
        *,
        depth: int | None = None,
        multipv: int | None = None,
        root_moves: Sequence[chess.Move] | None = None,
    ) -> PositionEval: ...

    def close(self) -> None: ...


def terminal_eval(board: chess.Board) -> PositionEval | None:
    """Eval of a game-over position without asking the engine (None if not over)."""
    if board.is_checkmate():
        return PositionEval(cp=None, mate=0, depth=0)
    if board.is_game_over(claim_draw=False):
        return PositionEval(cp=0, mate=None, depth=0)
    return None


def white_score(score: chess.engine.PovScore) -> tuple[int | None, int | None]:
    """(cp, mate) from White's POV."""
    s = score.white()
    mate = s.mate()
    return (None, mate) if mate is not None else (s.score(), None)


class StockfishEngine:
    """A long-lived Stockfish process. Use as a context manager or call `close()`."""

    def __init__(self, config: EngineConfig):
        self.config = config
        self._engine = chess.engine.SimpleEngine.popen_uci(config.path)
        self._engine.configure({"Threads": config.threads, "Hash": config.hash_mb})
        self.name: str = self._engine.id.get("name", "UCI engine")

    def __enter__(self) -> StockfishEngine:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def analyse(
        self,
        board: chess.Board,
        *,
        depth: int | None = None,
        multipv: int | None = None,
        root_moves: Sequence[chess.Move] | None = None,
    ) -> PositionEval:
        if (done := terminal_eval(board)) is not None:
            return done
        infos = self._engine.analyse(
            board,
            chess.engine.Limit(depth=depth or self.config.depth),
            multipv=multipv or self.config.multipv,
            root_moves=list(root_moves) if root_moves else None,
        )
        lines = []
        reached = 0
        for info in infos:
            pv = info.get("pv") or []
            if not pv or "score" not in info:
                continue
            cp, mate = white_score(info["score"])
            reached = max(reached, info.get("depth", 0))
            lines.append(
                LineEval(
                    move_uci=pv[0].uci(),
                    move_san=board.san(pv[0]),
                    cp=cp,
                    mate=mate,
                    pv=[m.uci() for m in pv],
                )
            )
        if not lines:
            raise chess.engine.EngineError(f"engine returned no lines for {board.fen()}")
        return PositionEval(cp=lines[0].cp, mate=lines[0].mate, depth=reached, lines=lines)

    def close(self) -> None:
        try:
            self._engine.quit()
        except (chess.engine.EngineError, chess.engine.EngineTerminatedError, TimeoutError):
            self._engine.close()
