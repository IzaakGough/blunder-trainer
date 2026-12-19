import { describe, expect, it } from 'vitest'
import {
  buildTimeline,
  dropToUci,
  isFinished,
  playMove,
  revealSolution,
  startSolve,
  timeTakenMs,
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
