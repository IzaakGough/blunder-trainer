import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAnalysisProgress, retryFailedAnalysis, type AnalysisProgress } from './api/analysis'
import { fetchGames, syncGames, type GameSummary } from './api/games'
import { GamesPage } from './GamesPage'

vi.mock('./api/games', () => ({ fetchGames: vi.fn(), syncGames: vi.fn() }))
vi.mock('./api/analysis', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/analysis')>()),
  fetchAnalysisProgress: vi.fn(),
  retryFailedAnalysis: vi.fn(),
}))
const mockFetchGames = vi.mocked(fetchGames)
const mockSyncGames = vi.mocked(syncGames)
const mockProgress = vi.mocked(fetchAnalysisProgress)
const mockRetry = vi.mocked(retryFailedAnalysis)

const game: GameSummary = {
  id: 1,
  source: 'lichess',
  external_id: 'abc12345',
  url: 'https://lichess.org/abc12345',
  played_at: '2026-12-11T14:40:00Z',
  speed: 'blitz',
  rated: true,
  time_control: '180+2',
  my_color: 'white',
  opponent_name: 'Opponent_A',
  my_rating: 1510,
  opponent_rating: 1495,
  result: '1-0',
  outcome: 'win',
  analysis_status: 'pending',
}

function prog(p: Partial<AnalysisProgress>): AnalysisProgress {
  return { total_games: 0, analysed: 0, pending: 0, running: 0, failed: 0, ...p }
}

describe('GamesPage', () => {
  beforeEach(() => {
    mockFetchGames.mockReset()
    mockSyncGames.mockReset()
    mockProgress.mockReset()
    mockRetry.mockReset()
    mockProgress.mockResolvedValue(prog({}))
  })

  it('shows an empty state before any sync', async () => {
    mockFetchGames.mockResolvedValue({ total: 0, items: [] })
    render(<GamesPage />)
    expect(await screen.findByText(/No games yet/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Analysis progress')).not.toBeInTheDocument()
  })

  it('syncs and lists the imported games', async () => {
    mockFetchGames
      .mockResolvedValueOnce({ total: 0, items: [] })
      .mockResolvedValueOnce({ total: 1, items: [game] })
    mockSyncGames.mockResolvedValue({
      results: [{ source: 'lichess', fetched: 1, imported: 1 }],
      total_games: 1,
    })
    render(<GamesPage />)
    await screen.findByText(/No games yet/)

    await userEvent.click(screen.getByRole('button', { name: 'Sync' }))

    expect(await screen.findByText('Imported 1 new game')).toBeInTheDocument()
    expect(screen.getByText('Opponent_A', { exact: false })).toBeInTheDocument()
    expect(screen.getByText('Won')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Lichess' })).toHaveAttribute(
      'href',
      'https://lichess.org/abc12345',
    )
  })

  it('shows the sync error', async () => {
    mockFetchGames.mockResolvedValue({ total: 0, items: [] })
    mockSyncGames.mockRejectedValue(new Error('Set your Lichess username in settings first'))
    render(<GamesPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Sync' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Set your Lichess username')
  })

  it('polls analysis progress until all jobs finish', async () => {
    mockFetchGames
      .mockResolvedValueOnce({ total: 1, items: [game] })
      .mockResolvedValueOnce({ total: 1, items: [{ ...game, analysis_status: 'running' }] })
      .mockResolvedValue({ total: 1, items: [{ ...game, analysis_status: 'done' }] })
    mockProgress
      .mockResolvedValueOnce(prog({ total_games: 1, pending: 1 }))
      .mockResolvedValueOnce(prog({ total_games: 1, running: 1 }))
      .mockResolvedValue(prog({ total_games: 1, analysed: 1 }))
    render(<GamesPage pollMs={10} />)

    expect(await screen.findByLabelText('Analysis progress')).toHaveTextContent('0 / 1 analysed')
    expect(screen.getByText('Queued')).toBeInTheDocument()
    expect(await screen.findByText('Analysing…')).toBeInTheDocument()
    expect(await screen.findByText('1 / 1 analysed')).toBeInTheDocument()
    expect(screen.getByText('Analysed')).toBeInTheDocument()

    // Nothing in flight any more: polling stops.
    const calls = mockProgress.mock.calls.length
    await new Promise((r) => setTimeout(r, 50))
    expect(mockProgress.mock.calls.length).toBe(calls)
  })

  it('offers to retry failed analyses', async () => {
    mockFetchGames.mockResolvedValue({ total: 1, items: [{ ...game, analysis_status: 'failed' }] })
    mockProgress.mockResolvedValueOnce(prog({ total_games: 1, failed: 1 }))
    mockRetry.mockResolvedValue(prog({ total_games: 1, pending: 1 }))
    render(<GamesPage pollMs={10_000} />)

    expect(await screen.findByText('Failed')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry failed' }))
    await waitFor(() => expect(mockRetry).toHaveBeenCalledOnce())
  })
})
