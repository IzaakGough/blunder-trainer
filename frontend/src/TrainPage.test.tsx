import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchNextPuzzle, recordAttempt, type TrainingPuzzle } from './api/train'
import App from './App'
import { TrainPage } from './TrainPage'

vi.mock('./api/train', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/train')>()),
  fetchNextPuzzle: vi.fn(),
  recordAttempt: vi.fn(),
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
const mockRecord = vi.mocked(recordAttempt)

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
  created_at: '2026-12-19T10:00:00Z',
  game_url: 'https://lichess.org/abcd1234',
  lichess_url: 'https://lichess.org/abcd1234#7',
  played_at: new Date(Date.now() - 15 * 86_400_000).toISOString(),
  opponent_name: 'Opponent_A',
  time_control: '180+2',
}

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
    mockNext.mockReset().mockResolvedValue(puzzle)
    mockRecord.mockReset().mockResolvedValue()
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
  })

  it('a correct move solves it and reveals the game move, arrows, type and link', async () => {
    render(<TrainPage />)
    await ready()
    expect(drop('h5', 'f7')).toBe(true)
    expect(await screen.findByText('✓ Correct!')).toBeInTheDocument()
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
    expect(mockRecord).toHaveBeenCalledWith(7, 'correct', expect.any(Number))
  })

  it('a wrong move fails; illegal moves snap back', async () => {
    render(<TrainPage />)
    await ready()
    expect(drop('a2', 'a5')).toBe(false)
    expect(mockRecord).not.toHaveBeenCalled()
    drop('b2', 'b3')
    expect(await screen.findByText('✗ Not the best move.')).toBeInTheDocument()
    expect(mockRecord).toHaveBeenCalledWith(7, 'failed', expect.any(Number))
  })

  it('show solution counts as a fail and reveals', async () => {
    render(<TrainPage />)
    await ready()
    await userEvent.click(screen.getByRole('button', { name: 'Show solution' }))
    expect(screen.getByText('Solution shown.')).toBeInTheDocument()
    expect(screen.getByText('Missed opportunity')).toBeInTheDocument()
    expect(mockRecord).toHaveBeenCalledWith(7, 'revealed', expect.any(Number))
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
    mockNext.mockResolvedValue({
      ...puzzle,
      prev_fen: PRE,
      best_line: ['h5f7'],
    })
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

  it('says when there are no puzzles', async () => {
    mockNext.mockResolvedValue(null)
    render(<TrainPage />)
    expect(await screen.findByText(/No puzzles yet/)).toBeInTheDocument()
  })
})

describe('App navigation', () => {
  beforeEach(() => {
    mockNext.mockReset().mockResolvedValue(null)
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
