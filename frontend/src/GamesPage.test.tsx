import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchGames, syncGames, type GameSummary } from './api/games'
import { GamesPage } from './GamesPage'

vi.mock('./api/games', () => ({ fetchGames: vi.fn(), syncGames: vi.fn() }))
const mockFetchGames = vi.mocked(fetchGames)
const mockSyncGames = vi.mocked(syncGames)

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
}

describe('GamesPage', () => {
  beforeEach(() => {
    mockFetchGames.mockReset()
    mockSyncGames.mockReset()
  })

  it('shows an empty state before any sync', async () => {
    mockFetchGames.mockResolvedValue({ total: 0, items: [] })
    render(<GamesPage />)
    expect(await screen.findByText(/No games yet/)).toBeInTheDocument()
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
})
