import { render, screen, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAnalysisProgress, retryFailedAnalysis, type AnalysisProgress } from './api/analysis'
import {
  backfillGames,
  fetchGames,
  fetchSyncStatus,
  SyncInProgressError,
  syncGames,
  type GameSummary,
  type SyncResponse,
  type SyncStatus,
} from './api/games'
import { GamesPage } from './GamesPage'

vi.mock('./api/games', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/games')>()),
  fetchGames: vi.fn(),
  syncGames: vi.fn(),
  backfillGames: vi.fn(),
  fetchSyncStatus: vi.fn(),
}))
vi.mock('./api/analysis', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/analysis')>()),
  fetchAnalysisProgress: vi.fn(),
  retryFailedAnalysis: vi.fn(),
}))
const mockFetchGames = vi.mocked(fetchGames)
const mockSyncGames = vi.mocked(syncGames)
const mockProgress = vi.mocked(fetchAnalysisProgress)
const mockRetry = vi.mocked(retryFailedAnalysis)
const mockBackfill = vi.mocked(backfillGames)
const mockSyncStatus = vi.mocked(fetchSyncStatus)

const FRESH: SyncStatus = {
  configured: true,
  last_synced_at: '2026-12-19T10:00:00Z',
  stale: false,
  stale_after_seconds: 600,
}
const STALE: SyncStatus = { ...FRESH, stale: true }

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
    mockBackfill.mockReset()
    mockSyncStatus.mockReset()
    mockProgress.mockResolvedValue(prog({}))
    mockSyncStatus.mockResolvedValue(FRESH)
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

  it('auto-syncs on open when stale, without blocking the page', async () => {
    mockSyncStatus.mockResolvedValue(STALE)
    mockFetchGames
      .mockResolvedValueOnce({ total: 1, items: [game] })
      .mockResolvedValue({ total: 2, items: [{ ...game, id: 2, opponent_name: 'Newer' }, game] })
    let finish!: (r: SyncResponse) => void
    mockSyncGames.mockReturnValue(new Promise((r) => (finish = r)))
    render(<GamesPage />)

    // The list and the buttons are there while the auto-sync runs.
    expect(await screen.findByText('Checking for new games…')).toBeInTheDocument()
    expect(screen.getByText('Opponent_A', { exact: false })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sync' })).toBeDisabled()

    finish({ results: [{ source: 'lichess', fetched: 1, imported: 1 }], total_games: 2 })
    expect(await screen.findByText('Synced 1 new game')).toBeInTheDocument()
    expect(screen.getByText('Newer', { exact: false })).toBeInTheDocument()
    expect(mockSyncGames).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'Sync' })).toBeEnabled()
  })

  it('does not auto-sync when the last sync is recent', async () => {
    mockFetchGames.mockResolvedValue({ total: 1, items: [game] })
    render(<GamesPage />)
    await screen.findByText('Won')
    await waitFor(() => expect(mockSyncStatus).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 20))
    expect(mockSyncGames).not.toHaveBeenCalled()
  })

  it('does not auto-sync before a username is configured', async () => {
    mockSyncStatus.mockResolvedValue({ ...STALE, configured: false, last_synced_at: null })
    mockFetchGames.mockResolvedValue({ total: 0, items: [] })
    render(<GamesPage />)
    await screen.findByText(/No games yet/)
    await new Promise((r) => setTimeout(r, 20))
    expect(mockSyncGames).not.toHaveBeenCalled()
  })

  it('auto-syncs only once per open, even under StrictMode', async () => {
    mockSyncStatus.mockResolvedValue(STALE)
    mockFetchGames.mockResolvedValue({ total: 0, items: [] })
    mockSyncGames.mockResolvedValue({ results: [], total_games: 0 })
    render(
      <StrictMode>
        <GamesPage />
      </StrictMode>,
    )
    await waitFor(() => expect(mockSyncGames).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 20))
    expect(mockSyncStatus).toHaveBeenCalledOnce()
    expect(mockSyncGames).toHaveBeenCalledOnce()
  })

  it('stays quiet if another tab is already syncing', async () => {
    mockSyncStatus.mockResolvedValue(STALE)
    mockFetchGames.mockResolvedValue({ total: 0, items: [] })
    mockSyncGames.mockRejectedValue(new SyncInProgressError())
    render(<GamesPage />)
    await waitFor(() => expect(mockSyncGames).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Sync' })).toBeEnabled())
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('imports older games and says whether more remain', async () => {
    mockFetchGames
      .mockResolvedValueOnce({ total: 1, items: [game] })
      .mockResolvedValue({ total: 201, items: [game] })
    mockBackfill
      .mockResolvedValueOnce({
        results: [{ source: 'lichess', fetched: 200, imported: 200, more_remaining: true }],
        total_games: 201,
      })
      .mockResolvedValueOnce({
        results: [{ source: 'lichess', fetched: 0, imported: 0, more_remaining: false }],
        total_games: 201,
      })
    render(<GamesPage />)
    await screen.findByText('Won')

    await userEvent.click(screen.getByRole('button', { name: 'Import older games' }))
    expect(await screen.findByText(/Imported 200 older games/)).toHaveTextContent(
      'More history likely remains',
    )
    expect(mockFetchGames).toHaveBeenCalledTimes(2) // list refreshed

    await userEvent.click(screen.getByRole('button', { name: 'Import older games' }))
    expect(await screen.findByText(/Imported 0 older games/)).toHaveTextContent(
      'No older games left',
    )
  })
})
