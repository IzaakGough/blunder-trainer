import { describe, expect, it } from 'vitest'
import {
  buildTimeline,
  dropToUci,
  isFinished,
  playReply,
  playMove,
  revealSolution,
  startSolve,
  timeTakenMs,
  toSolvePuzzle,
} from './solve'

// White to move: Qxf7# is mate, but the stored "best" move is Qxe5+ (to test the mate rule).
const SCHOLAR = 'r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4'
const puzzle = { fen: SCHOLAR, solution: ['h5e5'] }

describe('solve state', () => {
  it('starts solving at the puzzle position', () => {
    const s = startSolve(puzzle, 1000)
    expect(s).toMatchObject({
      fen: SCHOLAR,
      step: 0,
      moves: [],
      result: null,
      startedAt: 1000,
    })
    expect(isFinished(s)).toBe(false)
    expect(timeTakenMs(s)).toBeNull()
  })

  it('the solution move is correct and records the time taken', () => {
    const { state, feedback } = playMove(startSolve(puzzle, 1000), 'h5e5', 4500)
    expect(feedback).toBe('correct')
    expect(state.result).toBe('correct')
    expect(state.step).toBe(1)
    expect(state.moves).toEqual(['h5e5'])
    expect(state.fen).not.toBe(SCHOLAR)
    expect(timeTakenMs(state)).toBe(3500)
  })

  it('any checkmating move is also correct', () => {
    const { state, feedback } = playMove(startSolve(puzzle, 0), 'h5f7', 10)
    expect(feedback).toBe('correct')
    expect(state.result).toBe('correct')
  })

  it('any other legal move is wrong and ends the attempt', () => {
    const { state, feedback } = playMove(startSolve(puzzle, 0), 'a2a3', 2000)
    expect(feedback).toBe('wrong')
    expect(state.result).toBe('failed')
    expect(state.moves).toEqual(['a2a3'])
    expect(timeTakenMs(state)).toBe(2000)
  })

  it('illegal moves are rejected without changing the state', () => {
    const start = startSolve(puzzle, 0)
    const { state, feedback } = playMove(start, 'a2a5', 10)
    expect(feedback).toBe('illegal')
    expect(state).toBe(start)
  })

  it('show solution ends the attempt as revealed (a fail)', () => {
    const s = revealSolution(startSolve(puzzle, 100), 900)
    expect(s.result).toBe('revealed')
    expect(timeTakenMs(s)).toBe(800)
    expect(s.fen).toBe(SCHOLAR)
  })

  it('ignores moves and reveals after the attempt is over', () => {
    const { state: done } = playMove(startSolve(puzzle, 0), 'a2a3', 100)
    expect(playMove(done, 'h5e5', 200)).toEqual({
      state: done,
      feedback: 'ignored',
    })
    expect(revealSolution(done, 300)).toBe(done)
    const revealed = revealSolution(startSolve(puzzle, 0), 50)
    expect(playMove(revealed, 'h5e5', 60).feedback).toBe('ignored')
    expect(timeTakenMs(revealed)).toBe(50)
  })

  it('never reports negative time', () => {
    const s = revealSolution(startSolve(puzzle, 1000), 500)
    expect(timeTakenMs(s)).toBe(0)
  })
})

describe('dropToUci', () => {
  const promo = '8/P7/8/8/8/8/k7/4K3 w - - 0 1'
  it('passes normal moves through', () => {
    expect(dropToUci(SCHOLAR, 'h5', 'f7')).toBe('h5f7')
  })
  it('promotes to a queen by default, or to the expected piece', () => {
    expect(dropToUci(promo, 'a7', 'a8')).toBe('a7a8q')
    expect(dropToUci(promo, 'a7', 'a8', 'a7a8n')).toBe('a7a8n')
    expect(dropToUci(promo, 'a7', 'a8', 'e1d1')).toBe('a7a8q')
  })
})

describe('buildTimeline', () => {
  const start = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1'
  const afterE4 = 'rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1'

  it('pre-move position, puzzle position, then the line', () => {
    const { frames, puzzleIndex } = buildTimeline(start, 'e2e4', afterE4, ['e7e5', 'g1f3'])
    expect(puzzleIndex).toBe(1)
    expect(frames.map((f) => f.lastMove)).toEqual([null, 'e2e4', 'e7e5', 'g1f3'])
    expect(frames[0].fen).toBe(start)
    expect(frames[1].fen).toBe(afterE4)
  })

  it('works without a pre-move position and stops at an illegal line move', () => {
    const { frames, puzzleIndex } = buildTimeline(null, 'e2e4', afterE4, ['e7e5', 'e5e3'])
    expect(puzzleIndex).toBe(0)
    expect(frames.map((f) => f.lastMove)).toEqual([null, 'e7e5'])
  })
})

describe('multi-move lines', () => {
  // Back-rank mate in 2: Rd8+ Rxd8 Rxd8#. Rd7 is stored as "also winning" at step 0.
  const BACK_RANK = 'r5k1/5ppp/8/8/8/8/3R1PPP/3R2K1 w - - 0 1'
  const line = {
    fen: BACK_RANK,
    solution: ['d2d8', 'a8d8', 'd1d8'],
    alternatives: [['d2d7'], [], []],
  }

  function afterFirstPair() {
    const first = playMove(startSolve(line, 0), 'd2d8', 100)
    return playReply(first.state, 600)
  }

  it('a correct move awaits the opponent reply, which playReply plays', () => {
    const { state, feedback } = playMove(startSolve(line, 0), 'd2d8', 100)
    expect(feedback).toBe('correct')
    expect(state).toMatchObject({ step: 1, awaitingReply: true, result: null })
    expect(playMove(state, 'd1d8', 150).feedback).toBe('ignored') // not my turn yet
    const replied = playReply(state, 600)
    expect(replied).toMatchObject({
      step: 2,
      awaitingReply: false,
      result: null,
      moves: ['d2d8', 'a8d8'],
    })
    expect(playReply(replied, 700)).toBe(replied) // nothing due
  })

  it('solves the whole line; the last move finishes it', () => {
    const { state, feedback } = playMove(afterFirstPair(), 'd1d8', 2000)
    expect(feedback).toBe('correct')
    expect(state).toMatchObject({ result: 'correct', step: 3, hadAlternative: false })
    expect(state.moves).toEqual(['d2d8', 'a8d8', 'd1d8'])
    expect(timeTakenMs(state)).toBe(2000)
  })

  it('an also-winning move asks to try again without failing', () => {
    const start = startSolve(line, 0)
    const { state, feedback } = playMove(start, 'd2d7', 50)
    expect(feedback).toBe('alternative')
    expect(state).toMatchObject({ fen: BACK_RANK, step: 0, moves: [], result: null })
    expect(state.hadAlternative).toBe(true)
    const done = playReply(playMove(state, 'd2d8', 60).state, 70)
    const solved = playMove(done, 'd1d8', 80).state
    expect(solved.result).toBe('correct')
    expect(solved.hadAlternative).toBe(true) // remembered for grading
  })

  it('any mating move mid-line is correct and ends the puzzle', () => {
    const odd = { ...line, solution: ['d2d8', 'a8d8', 'h2h3', 'g8f8', 'd1d8'] }
    const s = playReply(playMove(startSolve(odd, 0), 'd2d8', 1).state, 2)
    const { state, feedback } = playMove(s, 'd1d8', 3)
    expect(feedback).toBe('correct')
    expect(state.result).toBe('correct')
  })

  it('a wrong move mid-line fails', () => {
    const { state, feedback } = playMove(afterFirstPair(), 'h2h3', 900)
    expect(feedback).toBe('wrong')
    expect(state.result).toBe('failed')
    expect(state.moves).toEqual(['d2d8', 'a8d8', 'h2h3'])
  })

  it('reveal works mid-line, even while a reply is due', () => {
    const { state } = playMove(startSolve(line, 0), 'd2d8', 100)
    const revealed = revealSolution(state, 200)
    expect(revealed).toMatchObject({ result: 'revealed', awaitingReply: false })
    expect(playReply(revealed, 300)).toBe(revealed)
  })

  it('the full line steps through as a timeline', () => {
    const { frames } = buildTimeline(null, null, BACK_RANK, line.solution)
    expect(frames.map((f) => f.lastMove)).toEqual([null, 'd2d8', 'a8d8', 'd1d8'])
  })

  it('builds the solve input from the API line, or the best move without one', () => {
    expect(toSolvePuzzle({ fen: BACK_RANK, best_move_uci: 'd2d8', line: null })).toEqual({
      fen: BACK_RANK,
      solution: ['d2d8'],
    })
    const api = {
      fen: BACK_RANK,
      best_move_uci: 'd2d8',
      line: [
        { uci: 'd2d8', san: 'Rd8+', alternatives: ['d2d7'] },
        { uci: 'a8d8', san: 'Rxd8', alternatives: [] },
        { uci: 'd1d8', san: 'Rxd8#', alternatives: [] },
      ],
    }
    expect(toSolvePuzzle(api)).toEqual(line)
  })
})
