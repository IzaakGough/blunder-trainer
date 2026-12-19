/**
 * Pure solve-state logic for the trainer (no React, no I/O; `now` is passed in).
 *
 * A puzzle is a `solution` line of UCI moves: my move first, alternating with the
 * opponent's replies, ending on my move (verified offline, see backend `app/lines.py`;
 * puzzles without a verified line are just `[best_move_uci]`). No engine runs here:
 *
 * - the stored move, or any move that mates (which ends the puzzle), is correct; then the
 *   opponent's stored reply is due (`awaitingReply`) and the UI plays it with
 *   `playReply` after a short delay;
 * - a stored "also winning" alternative gets `'alternative'` feedback ("good move, but
 *   there's a better one"): the board stays put, I try again, and `hadAlternative` is set;
 * - anything else is wrong and ends the attempt as failed.
 */
import { Chess } from 'chess.js'

export type AttemptResult = 'correct' | 'failed' | 'revealed'
export type MoveFeedback = 'correct' | 'alternative' | 'wrong' | 'illegal' | 'ignored'

export interface SolvePuzzle {
  /** Position with me to move. */
  fen: string
  /** UCI moves, mine first, alternating with the opponent's replies. */
  solution: string[]
  /** Per index of `solution` (my plies): other moves that also win there. */
  alternatives?: string[][]
}

export interface SolveState {
  puzzle: SolvePuzzle
  /** Live board position (after the moves played so far). */
  fen: string
  /** Index into `puzzle.solution` of the next move (mine, or the reply when awaited). */
  step: number
  /** Moves played on the live board so far (UCI), mine and the replies. */
  moves: string[]
  /** I found the move; the opponent's reply `solution[step]` is due (`playReply`). */
  awaitingReply: boolean
  /** I played an "also winning" alternative at some point. */
  hadAlternative: boolean
  /** null while solving; set once the attempt is over. */
  result: AttemptResult | null
  startedAt: number
  finishedAt: number | null
}

/** A puzzle's solve input from the API shape (falls back to the single best move). */
export function toSolvePuzzle(p: {
  fen: string
  best_move_uci: string
  line?: { uci: string; alternatives?: string[] }[] | null
}): SolvePuzzle {
  if (!p.line?.length) return { fen: p.fen, solution: [p.best_move_uci] }
  return {
    fen: p.fen,
    solution: p.line.map((s) => s.uci),
    alternatives: p.line.map((s) => s.alternatives ?? []),
  }
}

export function startSolve(puzzle: SolvePuzzle, now: number): SolveState {
  return {
    puzzle,
    fen: puzzle.fen,
    step: 0,
    moves: [],
    awaitingReply: false,
    hadAlternative: false,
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

/** I played `uci`: correct (the line's move, or any mate), also-good, wrong, or illegal. */
export function playMove(
  state: SolveState,
  uci: string,
  now: number,
): { state: SolveState; feedback: MoveFeedback } {
  if (isFinished(state) || state.awaitingReply) return { state, feedback: 'ignored' }
  const applied = applyUci(state.fen, uci)
  if (!applied) return { state, feedback: 'illegal' }

  const { solution, alternatives } = state.puzzle
  const correct = uci === solution[state.step] || applied.mate
  if (!correct && alternatives?.[state.step]?.includes(uci)) {
    return { state: { ...state, hadAlternative: true }, feedback: 'alternative' }
  }
  const next: SolveState = {
    ...state,
    fen: applied.fen,
    moves: [...state.moves, uci],
    step: state.step + 1,
  }
  if (!correct) {
    return {
      state: { ...next, result: 'failed', finishedAt: now },
      feedback: 'wrong',
    }
  }
  if (applied.mate || next.step >= solution.length) {
    return { state: { ...next, result: 'correct', finishedAt: now }, feedback: 'correct' }
  }
  return { state: { ...next, awaitingReply: true }, feedback: 'correct' }
}

/** Play the opponent's stored reply (after a correct move). No-op unless one is due. */
export function playReply(state: SolveState, now: number): SolveState {
  if (isFinished(state) || !state.awaitingReply) return state
  const reply = state.puzzle.solution[state.step]
  const applied = reply === undefined ? null : applyUci(state.fen, reply)
  if (!applied) {
    // A malformed line: I found every move there was to find.
    return { ...state, awaitingReply: false, result: 'correct', finishedAt: now }
  }
  const next: SolveState = {
    ...state,
    fen: applied.fen,
    moves: [...state.moves, reply],
    step: state.step + 1,
    awaitingReply: false,
  }
  if (next.step >= state.puzzle.solution.length) {
    return { ...next, result: 'correct', finishedAt: now }
  }
  return next
}

/** "Show solution": ends the attempt as a fail. No-op once finished. */
export function revealSolution(state: SolveState, now: number): SolveState {
  if (isFinished(state)) return state
  return { ...state, awaitingReply: false, result: 'revealed', finishedAt: now }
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
