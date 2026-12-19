import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchPuzzles, type PuzzleSummary } from './api/puzzles'
import App from './App'
import { ReviewPage } from './ReviewPage'

vi.mock('./api/puzzles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/puzzles')>()),
  fetchPuzzles: vi.fn(),
}))
// The real board needs layout APIs jsdom lacks; record what it was asked to draw instead.
vi.mock('react-chessboard', () => ({
  Chessboard: ({ options }: { options: Record<string, unknown> }) => (
    <div data-testid="board" data-options={JSON.stringify(options)} />
  ),
}))
const mockFetch = vi.mocked(fetchPuzzles)

const puzzle: PuzzleSummary = {
  id: 7,
  game_id: 3,
  ply: 22,
  type: 'missed_opportunity',
  fen: 'r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2',
  my_color: 'black',
  best_move_uci: 'g8f6',
  best_move_san: 'Nf6',
  best_line: ['g8f6', 'd2d4'],
  played_move_uci: 'a7a6',
  played_move_san: 'a6',
  win_before: 71.6,
  win_after_played: 40.2,
  win_after_best: 71.6,
  prev_move_uci: 'g1f3',
  detector_version: 1,
  line: null,
  line_version: null,
  created_at: '2026-12-19T10:00:00Z',
  game_url: 'https://lichess.org/abcd1234',
  lichess_url: 'https://lichess.org/abcd1234#22',
  played_at: '2026-12-11T14:40:00Z',
  opponent_name: 'Opponent_A',
  time_control: '180+2',
}

describe('ReviewPage', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('lists puzzles with board, type, moves, win% and Lichess link', async () => {
    mockFetch.mockResolvedValue({ total: 1, detector_version: 1, items: [puzzle] })
    render(<ReviewPage />)
    const card = await screen.findByLabelText('Puzzle 7')
    expect(within(card).getByText('Missed opportunity')).toBeInTheDocument()
    expect(within(card).getByText('11... a6 (72% → 40%)')).toBeInTheDocument()
    expect(within(card).getByText('Nf6 (72%)')).toBeInTheDocument()
    expect(within(card).getByRole('link', { name: 'Lichess' })).toHaveAttribute(
      'href',
      'https://lichess.org/abcd1234#22',
    )
    const options = JSON.parse(within(card).getByTestId('board').dataset.options!)
    expect(options.position).toBe(puzzle.fen)
    expect(options.boardOrientation).toBe('black')
    expect(options.allowDragging).toBe(false)
    expect(options.arrows.map((a: { startSquare: string; endSquare: string }) => a)).toEqual([
      expect.objectContaining({ startSquare: 'a7', endSquare: 'a6' }),
      expect.objectContaining({ startSquare: 'g8', endSquare: 'f6' }),
    ])
    expect(screen.getByText('1 puzzles · detector v1')).toBeInTheDocument()
  })

  it('filters by type', async () => {
    mockFetch.mockResolvedValue({ total: 0, detector_version: 1, items: [] })
    render(<ReviewPage />)
    expect(await screen.findByText('No puzzles yet.')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'blunder')
    await waitFor(() =>
      expect(mockFetch).toHaveBeenLastCalledWith({ type: 'blunder', limit: 500 }),
    )
  })

  it('shows an error when loading fails', async () => {
    mockFetch.mockRejectedValue(new Error('nope'))
    render(<ReviewPage />)
    expect(await screen.findByText('Could not load puzzles.')).toBeInTheDocument()
  })

  it('is served at /review only', async () => {
    mockFetch.mockResolvedValue({ total: 0, detector_version: 1, items: [] })
    render(<App path="/review" />)
    expect(screen.getByRole('heading', { name: 'Puzzle review' })).toBeInTheDocument()
    expect(await screen.findByText('No puzzles yet.')).toBeInTheDocument()
  })
})
