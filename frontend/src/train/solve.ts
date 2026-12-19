/**
 * Pure solve-state logic for the trainer (no React, no I/O; `now` is passed in).
 *
 * A puzzle is a `solution` line of UCI moves starting with MY move. Today (#6) every
 * puzzle is a single move (`[best_move_uci]`). Multi-move lines (#7) slot in at
 * `playMove`'s "correct but not the last step" branch: auto-play the opponent's reply
 * (`solution[step + 1]`) and advance `step` by 2; an "also good, find the best" response
 * becomes another `MoveFeedback` that leaves the state solving.
 */
import { Chess } from 'chess.js'

export type AttemptResult = 'correct' | 'failed' | 'revealed'
export type MoveFeedback = 'correct' | 'wrong' | 'illegal' | 'ignored'

export interface SolvePuzzle {
  /** Position with me to move. */
  fen: string
  /** UCI moves, mine first, alternating with the opponent's replies. */
  solution: string[]
}

export interface SolveState {
  puzzle: SolvePuzzle
  /** Live board position (after any moves I've played). */
  fen: string
  /** Index into `puzzle.solution` of the move I'm expected to find next. */
  step: number
  /** Moves played on the live board so far (UCI). */
  moves: string[]
  /** null while solving; set once the attempt is over. */
  result: AttemptResult | null
  startedAt: number
  finishedAt: number | null
}

export function startSolve(puzzle: SolvePuzzle, now: number): SolveState {
  return {
    puzzle,
    fen: puzzle.fen,
    step: 0,
    moves: [],
    result: null,
    startedAt: now,
    finishedAt: null,
  }
}

export const isFinished = (state: SolveState) => state.result !== null

/** Time the attempt took (ms), or null while still solving. */
export function timeTakenMs(state: SolveState): number | null {
  return state.finishedAt === null ? null : Math.max(0, state.finishedAt - state.startedAt)
}

/** Apply a UCI move to a FEN; null if it's illegal (or the FEN is invalid). */
export function applyUci(
  fen: string,
  uci: string,
): { fen: string; san: string; mate: boolean } | null {
  try {
    const chess = new Chess(fen)
    const move = chess.move({
      from: uci.slice(0, 2),
      to: uci.slice(2, 4),
      promotion: uci[4],
    })
    return { fen: chess.fen(), san: move.san, mate: chess.isCheckmate() }
  } catch {
    return null
  }
}

/** I played `uci`: correct (the solution move, or any mate), wrong, or illegal. */
export function playMove(
  state: SolveState,
  uci: string,
  now: number,
): { state: SolveState; feedback: MoveFeedback } {
  if (isFinished(state)) return { state, feedback: 'ignored' }
  const applied = applyUci(state.fen, uci)
  if (!applied) return { state, feedback: 'illegal' }

  const expected = state.puzzle.solution[state.step]
  const correct = uci === expected || applied.mate
  const next: SolveState = {
    ...state,
    fen: applied.fen,
    moves: [...state.moves, uci],
  }
  if (!correct) {
    return {
      state: { ...next, result: 'failed', finishedAt: now },
      feedback: 'wrong',
    }
  }
  // #7: if the line continues, auto-play solution[step + 1] here and keep solving.
  return {
    state: {
      ...next,
      step: state.step + 1,
      result: 'correct',
      finishedAt: now,
    },
    feedback: 'correct',
  }
}

/** "Show solution": ends the attempt as a fail. No-op once finished. */
export function revealSolution(state: SolveState, now: number): SolveState {
  if (isFinished(state)) return state
  return { ...state, result: 'revealed', finishedAt: now }
}

/**
 * The UCI move for a drag from `from` to `to` in `fen`. Pawn moves to the last rank
 * promote to the expected move's piece when it's the same move, else to a queen.
 */
export function dropToUci(fen: string, from: string, to: string, expected?: string): string {
  const uci = from + to
  let piece
  try {
    piece = new Chess(fen).get(from as Parameters<Chess['get']>[0])
  } catch {
    return uci
  }
  const lastRank = to[1] === '8' || to[1] === '1'
  if (piece?.type !== 'p' || !lastRank) return uci
  return expected?.startsWith(uci) && expected.length === 5 ? expected : `${uci}q`
}

export interface Frame {
  fen: string
  /** The move that led here (UCI), for highlighting. */
  lastMove: string | null
}

/**
 * Positions to step through with the arrow keys: before the opponent's last move (if
 * known), the puzzle position, then each move of `line` (stops at an illegal move).
 * `puzzleIndex` is the puzzle position's index.
 */
export function buildTimeline(
  prevFen: string | null,
  prevMove: string | null,
  fen: string,
  line: string[] = [],
): { frames: Frame[]; puzzleIndex: number } {
  const frames: Frame[] = []
  if (prevFen && prevMove && applyUci(prevFen, prevMove)) {
    frames.push({ fen: prevFen, lastMove: null })
  }
  const puzzleIndex = frames.length
  frames.push({ fen, lastMove: frames.length ? prevMove : null })
  let current = fen
  for (const uci of line) {
    const applied = applyUci(current, uci)
    if (!applied) break
    current = applied.fen
    frames.push({ fen: current, lastMove: uci })
  }
  return { frames, puzzleIndex }
}
