import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchStats, type Stats } from './api/stats'
import App from './App'
import { StatsPage } from './StatsPage'

vi.mock('./api/stats', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/stats')>()),
  fetchStats: vi.fn(),
}))
const mockFetch = vi.mocked(fetchStats)

const empty: Stats = {
  timezone: 'Europe/London',
  practice: {
    solved: 0,
    attempts: 0,
    correct: 0,
    accuracy: null,
    streak_days: 0,
    reviews_due: 0,
    learned: 0,
    puzzles_total: 0,
  },
  games: {
    games_analysed: 0,
    blunders: 0,
    blunder_threshold: 20,
    weekly: [],
    by_phase: [],
    by_speed: [],
    by_color: [],
  },
  repeat_mistakes: [],
}

const rate = (key: string, games: number, blunders: number) => ({
  key,
  games,
  blunders,
  per_game: games ? blunders / games : null,
})

const full: Stats = {
  ...empty,
  practice: {
    solved: 12,
    attempts: 20,
    correct: 15,
    accuracy: 0.75,
    streak_days: 3,
    reviews_due: 4,
    learned: 2,
    puzzles_total: 30,
  },
  games: {
    games_analysed: 5,
    blunders: 7,
    blunder_threshold: 20,
    weekly: [
      { week_start: '2026-11-30', ...rate('2026-11-30', 3, 6) },
      { week_start: '2026-12-07', ...rate('2026-12-07', 0, 0) },
      { week_start: '2026-12-14', ...rate('2026-12-14', 2, 1) },
    ],
    by_phase: [rate('opening', 5, 1), rate('middlegame', 5, 4), rate('endgame', 5, 2)],
    by_speed: [rate('blitz', 4, 6), rate('rapid', 1, 1)],
    by_color: [rate('white', 3, 5), rate('black', 2, 2)],
  },
  repeat_mistakes: [
    { week_start: '2026-12-07', count: 2 },
    { week_start: '2026-12-14', count: 0 },
  ],
}

describe('StatsPage', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('is in the nav and routed at /stats', async () => {
    mockFetch.mockResolvedValue(empty)
    render(<App path="/stats" />)
    expect(screen.getByRole('link', { name: 'Stats' })).toHaveAttribute('aria-current', 'page')
    expect(await screen.findByRole('region', { name: 'Stats' })).toBeInTheDocument()
  })

  it('shows empty states without data', async () => {
    mockFetch.mockResolvedValue(empty)
    render(<StatsPage />)
    expect(await screen.findByText(/No analysed games yet/)).toBeInTheDocument()
    expect(screen.getByText(/counted once you start training/)).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    const tiles = screen.getByRole('list', { name: 'Practice stats' })
    expect(within(tiles).getByText('Accuracy').nextSibling).toHaveTextContent('–')
    expect(within(tiles).getByText('Streak').nextSibling).toHaveTextContent('0 days')
  })

  it('renders tiles, the weekly chart with gaps, breakdowns and repeat mistakes', async () => {
    mockFetch.mockResolvedValue(full)
    const { container } = render(<StatsPage />)
    const tiles = await screen.findByRole('list', { name: 'Practice stats' })
    const value = (label: string) => within(tiles).getByText(label).nextSibling
    expect(value('Puzzles solved')).toHaveTextContent('12')
    expect(value('Accuracy')).toHaveTextContent('75%')
    expect(value('Streak')).toHaveTextContent('3 days')
    expect(value('Reviews due today')).toHaveTextContent('4')
    expect(value('Learned')).toHaveTextContent('2')
    expect(value('Puzzles')).toHaveTextContent('30')

    const chart = screen.getByRole('img', { name: 'Blunders per game by week' })
    // The empty middle week is a gap: two line runs, two dots.
    expect(chart.querySelectorAll('.series-line')).toHaveLength(2)
    expect(chart.querySelectorAll('.series-dot')).toHaveLength(2)

    // Keyboard focus shows the tooltip for the latest week, with its games count.
    fireEvent.focus(chart)
    const tip = screen.getByRole('status')
    expect(tip).toHaveTextContent('0.50')
    expect(tip).toHaveTextContent('1 blunder in 2 games')
    fireEvent.keyDown(chart, { key: 'ArrowLeft' })
    expect(screen.getByRole('status')).toHaveTextContent('No games')

    // Table view carries every value.
    const table = container.querySelector('.chart-table table') as HTMLTableElement
    expect(within(table).getByText('2.00')).toBeInTheDocument()
    expect(within(table).getByText('6 blunders in 3 games')).toBeInTheDocument()

    const phase = screen.getByRole('figure', { name: 'By game phase' })
    expect(within(phase).getByText('Middlegame')).toBeInTheDocument()
    expect(within(phase).getByText('0.8')).toBeInTheDocument()
    const speed = screen.getByRole('figure', { name: 'By time control' })
    expect(within(speed).getByText('1.5')).toBeInTheDocument()
    expect(within(speed).getByText('· 4 games')).toBeInTheDocument()
    const colour = screen.getByRole('figure', { name: 'By colour' })
    expect(within(colour).getByText('1.7')).toBeInTheDocument()

    const repeats = screen.getByRole('img', { name: 'Repeat mistakes by week' })
    expect(repeats.querySelectorAll('.series-bar')).toHaveLength(1) // zero weeks draw nothing
  })

  it('shows an error when loading fails', async () => {
    mockFetch.mockRejectedValue(new Error('nope'))
    render(<StatsPage />)
    expect(await screen.findByText('Could not load stats.')).toBeInTheDocument()
  })
})
