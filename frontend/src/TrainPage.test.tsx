import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reportPuzzle } from './api/puzzles'
import {
  fetchNextPuzzle,
  fetchPracticePuzzle,
  recordAttempt,
  type Attempt,
  type NextPuzzle,
  type SessionProgress,
  type TrainingPuzzle,
} from './api/train'
import App from './App'
import { TrainPage } from './TrainPage'
import { applyUci } from './train/solve'

vi.mock('./api/train', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/train')>()),
  fetchNextPuzzle: vi.fn(),
  fetchPracticePuzzle: vi.fn(),
  recordAttempt: vi.fn(),
}))
vi.mock('./api/puzzles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/puzzles')>()),
  reportPuzzle: vi.fn(),
}))

type BoardOptions = {
  position: string
  boardOrientation: string
  allowDragging: boolean
  arrows: { startSquare: string; endSquare: string; color: string }[]
  onPieceDrop: (args: { sourceSquare: string; targetSquare: string | null }) => boolean
}
let board: BoardOptions
// The real board needs layout APIs jsdom lacks; record what it was asked to draw instead.
vi.mock('react-chessboard', () => ({
  Chessboard: ({ options }: { options: BoardOptions }) => {
    board = options
    return <div data-testid="board" data-position={options.position} />
  },
}))

const mockNext = vi.mocked(fetchNextPuzzle)
const mockPractice = vi.mocked(fetchPracticePuzzle)
const mockRecord = vi.mocked(recordAttempt)
const mockReport = vi.mocked(reportPuzzle)

const PRE = 'r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3'
const FEN = 'r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4'

const puzzle: TrainingPuzzle = {
  id: 7,
  game_id: 3,
  ply: 7,
  type: 'missed_opportunity',
  fen: FEN,
  prev_fen: null,
  my_color: 'white',
  best_move_uci: 'h5f7',
  best_move_san: 'Qxf7#',
  best_line: ['h5f7'],
  played_move_uci: 'a2a3',
  played_move_san: 'a3',
  win_before: 90.4,
  win_after_played: 20.2,
  win_after_best: 100,
  prev_move_uci: 'g8f6',
  detector_version: 1,
  line: null,
  line_version: null,
  created_at: '2026-12-19T10:00:00Z',
  reported_at: null,
  report_reason: null,
  game_url: 'https://lichess.org/abcd1234',
  lichess_url: 'https://lichess.org/abcd1234#7',
  played_at: new Date(Date.now() - 15 * 86_400_000).toISOString(),
  opponent_name: 'Opponent_A',
  time_control: '180+2',
  miss_count: 1,
  occurrences: [],
}

const progress: SessionProgress = {
  reviews_done: 3,
  reviews_total: 8,
  new_done: 2,
  new_total: 10,
  new_per_day: 10,
  due_tomorrow: 4,
  puzzles_total: 40,
  learned: 5,
}
const next = (p: TrainingPuzzle | null, extra: Partial<SessionProgress> = {}): NextPuzzle => ({
  puzzle: p,
  kind: p ? 'review' : null,
  progress: { ...progress, ...extra },
})
const saved = (result: Attempt['result']): Attempt => ({
  id: 1,
  puzzle_id: 7,
  result,
  time_taken_ms: 1000,
  grade: result === 'correct' ? 'easy' : 'again',
  had_alternative: false,
  mode: 'session',
  created_at: new Date().toISOString(),
  next_due: new Date(Date.now() + 4 * 86_400_000).toISOString(),
  interval_days: 4,
})

function drop(from: string, to: string): boolean {
  let ok = false
  act(() => {
    ok = board.onPieceDrop({ sourceSquare: from, targetSquare: to })
  })
  return ok
}

async function ready() {
  await waitFor(() => expect(board?.allowDragging).toBe(true))
}

describe('TrainPage', () => {
  beforeEach(() => {
    board = undefined as unknown as BoardOptions
    mockNext.mockReset().mockResolvedValue(next(puzzle))
    mockPractice.mockReset()
    mockRecord.mockReset().mockImplementation(async (_id, result) => saved(result))
    mockReport.mockReset().mockImplementation(async (id, reason) => ({
      puzzle_id: id,
      reported_at: new Date().toISOString(),
      report_reason: reason ?? null,
    }))
  })

  it('shows only the game caption before solving, never the puzzle type', async () => {
    render(<TrainPage />)
    await ready()
    expect(screen.getByText('vs. Opponent_A · 3+2 · 2 weeks ago')).toBeInTheDocument()
    expect(screen.queryByText(/missed opportunity|blunder/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Qxf7|a3\?/)).not.toBeInTheDocument()
    expect(board.boardOrientation).toBe('white')
    expect(board.position).toBe(FEN)
    expect(board.arrows).toEqual([])
    expect(screen.getByLabelText('Session progress')).toHaveTextContent(
      'Reviews 3/8 · New 2/10 · Learned 5',
    )
  })

  it('a correct move solves it and reveals the game move, arrows, type and link', async () => {
    render(<TrainPage />)
    await ready()
    expect(drop('h5', 'f7')).toBe(true)
    expect(await screen.findByText('✓ Correct!')).toBeInTheDocument()
    expect(screen.queryByText(/missed this/)).toBeNull()
    expect(screen.getByText(/In the game you played/)).toHaveTextContent(
      'In the game you played a3? (win% 90 → 20)',
    )
    expect(screen.getByText('Missed opportunity')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'View move on Lichess' })).toHaveAttribute(
      'href',
      'https://lichess.org/abcd1234#7',
    )
    expect(board.arrows.map((a) => [a.startSquare, a.endSquare, a.color])).toEqual([
      ['a2', 'a3', expect.stringContaining('198')],
      ['h5', 'f7', expect.stringContaining('46')],
    ])
    expect(board.allowDragging).toBe(false)
    expect(mockRecord).toHaveBeenCalledWith(7, 'correct', expect.any(Number), {
      hadAlternative: false, mode: 'session',
    })
    expect(await screen.findByText('See again in 4 days')).toBeInTheDocument()
  })

  it('a repeat mistake shows the miss count with a link to each game', async () => {
    const occurrence = (game: string, played: string, days: number, lapse: boolean) => ({
      game_id: days,
      ply: 7,
      played_move_uci: 'a2a3',
      played_move_san: played,
      win_before: 90,
      win_after_played: 20,
      win_after_best: 100,
      caused_lapse: lapse,
      created_at: '2026-12-19T10:00:00Z',
      lichess_url: `https://lichess.org/${game}#7`,
      played_at: new Date(Date.now() - days * 86_400_000).toISOString(),
      opponent_name: `Opp_${game}`,
    })
    mockNext.mockResolvedValue(
      next({
        ...puzzle,
        miss_count: 2,
        occurrences: [occurrence('new1', 'a3', 2, true), occurrence('old1', 'b3', 15, false)],
      }),
    )
    render(<TrainPage />)
    await ready()
    expect(screen.queryByText(/missed this/)).toBeNull()
    drop('h5', 'f7')
    expect(await screen.findByText("You've missed this 2 times")).toBeInTheDocument()
    expect(screen.getByText(/In your latest game you played/)).toBeInTheDocument()
    const misses = screen.getByLabelText('Missed in games')
    expect(misses).toHaveTextContent('2 days ago vs. Opp_new1: a3? (after training it)')
    expect(misses).toHaveTextContent('2 weeks ago vs. Opp_old1: b3?')
    expect(
      within(misses)
        .getAllByRole('link')
        .map((l) => l.getAttribute('href')),
    ).toEqual(['https://lichess.org/new1#7', 'https://lichess.org/old1#7'])
  })

  it('a wrong move fails; illegal moves snap back', async () => {
    render(<TrainPage />)
    await ready()
    expect(drop('a2', 'a5')).toBe(false)
    expect(mockRecord).not.toHaveBeenCalled()
    drop('b2', 'b3')
    expect(await screen.findByText('✗ Not the best move.')).toBeInTheDocument()
    expect(mockRecord).toHaveBeenCalledWith(7, 'failed', expect.any(Number), { hadAlternative: false, mode: 'session' })
  })

  it('show solution counts as a fail and reveals', async () => {
    render(<TrainPage />)
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Show solution' }))
    expect(screen.getByText('Solution shown.')).toBeInTheDocument()
    expect(screen.getByText('Missed opportunity')).toBeInTheDocument()
    expect(mockRecord).toHaveBeenCalledWith(7, 'revealed', expect.any(Number), { hadAlternative: false, mode: 'session' })
  })

  it('Enter loads the next puzzle once solved', async () => {
    render(<TrainPage />)
    await ready()
    await userEvent.keyboard('{Enter}')
    expect(mockNext).toHaveBeenCalledTimes(1) // not while solving
    drop('b2', 'b3')
    await screen.findByText('✗ Not the best move.')
    expect(screen.getByRole('button', { name: 'Next puzzle' })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(mockNext).toHaveBeenLastCalledWith(7))
    expect(mockNext).toHaveBeenCalledTimes(2)
    await ready()
    expect(screen.queryByText('✗ Not the best move.')).not.toBeInTheDocument()
  })

  it('animates the opponent move in, and arrow keys step through the position', async () => {
    mockNext.mockResolvedValue(
      next({
        ...puzzle,
        prev_fen: PRE,
        best_line: ['h5f7'],
      }),
    )
    render(<TrainPage />)
    await waitFor(() => expect(board?.position).toBe(PRE))
    expect(board.allowDragging).toBe(false)
    await waitFor(() => expect(board.position).toBe(FEN), { timeout: 2000 })
    await ready()

    await userEvent.keyboard('{ArrowLeft}')
    expect(board.position).toBe(PRE)
    expect(board.allowDragging).toBe(false)
    await userEvent.keyboard('{ArrowRight}{ArrowRight}')
    expect(board.position).toBe(FEN) // can't step past the puzzle while solving

    await userEvent.click(screen.getByRole('button', { name: 'Show solution' }))
    await userEvent.keyboard('{ArrowRight}')
    expect(board.position).not.toBe(FEN) // the solution line
    expect(board.arrows).toEqual([])
    await userEvent.keyboard('{ArrowLeft}')
    expect(board.arrows).toHaveLength(2)
  })

  it('reporting while solving skips to the next puzzle without recording an attempt', async () => {
    render(<TrainPage />)
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Report bad puzzle' }))
    await userEvent.click(screen.getByRole('button', { name: 'Not a real tactic' }))
    expect(mockReport).toHaveBeenCalledWith(7, 'Not a real tactic')
    await waitFor(() => expect(mockNext).toHaveBeenLastCalledWith(7))
    expect(mockNext).toHaveBeenCalledTimes(2)
    expect(mockRecord).not.toHaveBeenCalled()
  })

  it('reports from the reveal panel with a typed reason (or none), then Next still works', async () => {
    render(<TrainPage />)
    await ready()
    drop('h5', 'f7')
    await screen.findByText('See again in 4 days')
    await userEvent.click(screen.getByRole('button', { name: 'Report bad puzzle' }))
    await userEvent.type(screen.getByLabelText('Other reason'), 'engine line is odd')
    await userEvent.click(screen.getByRole('button', { name: 'Report' }))
    expect(mockReport).toHaveBeenCalledWith(7, 'engine line is odd')
    expect(await screen.findByText(/Reported: hidden from training/)).toBeInTheDocument()
    expect(screen.queryByText(/See again/)).not.toBeInTheDocument()
    expect(mockNext).toHaveBeenCalledTimes(1) // stays on the reveal panel
    await userEvent.click(screen.getByRole('button', { name: 'Next puzzle' }))
    await waitFor(() => expect(mockNext).toHaveBeenCalledTimes(2))
    await ready()
    expect(screen.queryByText(/Reported:/)).not.toBeInTheDocument()
  })

  it('reports without a reason and shows an error if reporting fails', async () => {
    mockReport.mockRejectedValueOnce(new Error('500'))
    render(<TrainPage />)
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Report bad puzzle' }))
    await userEvent.click(screen.getByRole('button', { name: 'Report' }))
    expect(mockReport).toHaveBeenCalledWith(7, undefined)
    expect(await screen.findByText('Could not report this puzzle.')).toBeInTheDocument()
    expect(mockNext).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('button', { name: 'Report bad puzzle' })).toBeInTheDocument()
  })

  it('says when there are no puzzles', async () => {
    mockNext.mockResolvedValue(next(null, { puzzles_total: 0, learned: 0 }))
    render(<TrainPage />)
    expect(await screen.findByText(/No puzzles yet/)).toBeInTheDocument()
  })

  it("says when today's session is done, with tomorrow's due count", async () => {
    mockNext.mockResolvedValue(next(null, { reviews_done: 8, new_done: 10 }))
    render(<TrainPage />)
    expect(await screen.findByText("Today's session is done")).toBeInTheDocument()
    expect(
      screen.getByText(/You trained 18 puzzles today\. Tomorrow: 4 reviews due \+ up to 10 new\./),
    ).toBeInTheDocument()
    expect(screen.getByText(/Free practice/)).toBeInTheDocument()
  })

  it('free practice from the session-done screen records practice attempts', async () => {
    mockNext.mockResolvedValue(next(null, { learned: 1 }))
    mockPractice.mockResolvedValue({ ...next(puzzle, { learned: 1 }), kind: 'practice' })
    mockRecord.mockImplementation(async (_id, result) => ({
      ...saved(result),
      mode: 'practice',
    }))
    render(<TrainPage />)
    expect(await screen.findByLabelText('Learned')).toHaveTextContent('Learned: 1 puzzle')
    await userEvent.click(screen.getByRole('button', { name: 'Free practice' }))
    await ready()
    expect(mockPractice).toHaveBeenCalledWith(undefined)
    expect(screen.getByLabelText('Session progress')).toHaveTextContent(
      "Free practice (doesn't change your schedule) · Learned 1",
    )
    drop('h5', 'f7')
    expect(await screen.findByText('Practice: schedule unchanged')).toBeInTheDocument()
    expect(screen.queryByText(/See again/)).not.toBeInTheDocument()
    expect(mockRecord).toHaveBeenCalledWith(7, 'correct', expect.any(Number), {
      hadAlternative: false,
      mode: 'practice',
    })
    // Next keeps practising and excludes the puzzle just shown.
    await userEvent.click(screen.getByRole('button', { name: 'Next puzzle' }))
    await waitFor(() => expect(mockPractice).toHaveBeenLastCalledWith(7))
    expect(mockNext).toHaveBeenCalledTimes(1)
  })

  it('toggles free practice from the Train page at any time, and back', async () => {
    mockPractice.mockResolvedValue({ ...next({ ...puzzle, id: 9 }), kind: 'practice' })
    render(<TrainPage />)
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Free practice' }))
    await waitFor(() => expect(mockPractice).toHaveBeenCalledWith(7))
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Show solution' }))
    expect(mockRecord).toHaveBeenCalledWith(9, 'revealed', expect.any(Number), {
      hadAlternative: false,
      mode: 'practice',
    })
    await userEvent.click(screen.getByRole('button', { name: 'Back to daily session' }))
    await waitFor(() => expect(mockNext).toHaveBeenLastCalledWith(9))
    await ready()
    expect(screen.getByLabelText('Session progress')).toHaveTextContent('Reviews 3/8')
  })

  it('says when there is nothing to practise (all learned)', async () => {
    mockNext.mockResolvedValue(next(null, { puzzles_total: 0, learned: 3 }))
    mockPractice.mockResolvedValue(next(null, { puzzles_total: 0, learned: 3 }))
    render(<TrainPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Free practice' }))
    expect(await screen.findByText(/Nothing to practise/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Back to daily session' }))
    expect(await screen.findByText("Today's session is done")).toBeInTheDocument()
  })

  it('does not show the next due date if saving failed', async () => {
    mockRecord.mockRejectedValue(new Error('500'))
    render(<TrainPage />)
    await ready()
    drop('h5', 'f7')
    expect(await screen.findByText('Could not save this attempt.')).toBeInTheDocument()
    expect(screen.queryByText(/See again/)).not.toBeInTheDocument()
  })
})

describe('TrainPage multi-move lines', () => {
  // Back-rank mate in 2: Rd8+ Rxd8 Rxd8#; Rd7 is stored as "also winning".
  const BR = 'r5k1/5ppp/8/8/8/8/3R1PPP/3R2K1 w - - 0 4'
  const AFTER_REPLY = applyUci(applyUci(BR, 'd2d8')!.fen, 'a8d8')!.fen
  const MATED = applyUci(AFTER_REPLY, 'd1d8')!.fen
  const linePuzzle: TrainingPuzzle = {
    ...puzzle,
    fen: BR,
    best_move_uci: 'd2d8',
    best_move_san: 'Rd8+',
    best_line: ['d2d8', 'a8d8', 'd1d8', 'g8f8'],
    played_move_uci: 'h2h3',
    played_move_san: 'h3',
    line: [
      { uci: 'd2d8', san: 'Rd8+', alternatives: ['d2d7'] },
      { uci: 'a8d8', san: 'Rxd8', alternatives: [] },
      { uci: 'd1d8', san: 'Rxd8#', alternatives: [] },
    ],
    line_version: 1,
  }

  beforeEach(() => {
    board = undefined as unknown as BoardOptions
    mockNext.mockReset().mockResolvedValue(next(linePuzzle))
    mockRecord.mockReset().mockImplementation(async (_id, result) => saved(result))
  })

  async function solveFirstPair() {
    expect(drop('d2', 'd8')).toBe(true)
    expect(screen.getByRole('status')).toHaveTextContent('Correct, keep going')
    expect(board.allowDragging).toBe(false) // the reply is coming
    await waitFor(() => expect(board.position).toBe(AFTER_REPLY))
    await ready()
  }

  it('auto-plays the reply and solves the whole line', async () => {
    render(<TrainPage />)
    await ready()
    await solveFirstPair()
    expect(mockRecord).not.toHaveBeenCalled()
    drop('d1', 'd8')
    expect(await screen.findByText('✓ Correct!')).toBeInTheDocument()
    expect(screen.getByText(/^Line:/)).toHaveTextContent('Line: 4. Rd8+ Rxd8 5. Rxd8#')
    expect(mockRecord).toHaveBeenCalledWith(7, 'correct', expect.any(Number), {
      hadAlternative: false, mode: 'session',
    })
  })

  it('an also-winning move asks to try again and is recorded', async () => {
    render(<TrainPage />)
    await ready()
    expect(drop('d2', 'd7')).toBe(false) // snaps back
    expect(screen.getByRole('status')).toHaveTextContent(
      "Good move, but there's a better one. Try again.",
    )
    expect(board.position).toBe(BR)
    expect(board.allowDragging).toBe(true)
    await solveFirstPair()
    drop('d1', 'd8')
    await screen.findByText('✓ Correct!')
    expect(mockRecord).toHaveBeenCalledWith(7, 'correct', expect.any(Number), {
      hadAlternative: true,
      mode: 'session',
    })
  })

  it('a wrong move mid-line fails', async () => {
    render(<TrainPage />)
    await ready()
    await solveFirstPair()
    drop('h2', 'h3')
    expect(await screen.findByText('✗ Not the best move.')).toBeInTheDocument()
    expect(mockRecord).toHaveBeenCalledWith(7, 'failed', expect.any(Number), {
      hadAlternative: false, mode: 'session',
    })
  })

  it('show solution steps through the whole verified line', async () => {
    render(<TrainPage />)
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Show solution' }))
    expect(board.position).toBe(BR)
    await waitFor(() => expect(board.position).toBe(AFTER_REPLY), { timeout: 4000 })
    await waitFor(() => expect(board.position).toBe(MATED), { timeout: 4000 })
    await new Promise((r) => setTimeout(r, 1200))
    expect(board.position).toBe(MATED) // stays on the final position
    await userEvent.keyboard('{ArrowRight}')
    expect(board.position).toBe(MATED)
  }, 15000)
})

describe('App navigation', () => {
  beforeEach(() => {
    mockNext.mockReset().mockResolvedValue(next(null, { puzzles_total: 0, learned: 0 }))
  })

  it('links Games and Train (not Review) and renders the Train page', async () => {
    render(<App path="/train" />)
    const nav = screen.getByRole('navigation', { name: 'Main' })
    expect(nav).toHaveTextContent('GamesTrain')
    expect(screen.getByRole('link', { name: 'Train' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Games' })).not.toHaveAttribute('aria-current')
    expect(await screen.findByText(/No puzzles yet/)).toBeInTheDocument()
  })
})
