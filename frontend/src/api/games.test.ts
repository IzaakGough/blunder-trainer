import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import {
  backfillGames,
  fetchGames,
  saveSettings,
  shouldAutoSync,
  SyncInProgressError,
  syncGames,
  type SyncStatus,
} from './games'

const status = (s: Partial<SyncStatus>): SyncStatus => ({
  configured: true,
  last_synced_at: null,
  stale: true,
  stale_after_seconds: 600,
  ...s,
})

describe('games api', () => {
  it('lists games via GET /api/games', async () => {
    const fetchMock = vi.fn(async (_req: Request) => Response.json({ total: 0, items: [] }))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(fetchGames(client)).resolves.toEqual({ total: 0, items: [] })
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/games')
  })

  it('surfaces the backend error detail when sync fails', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => Response.json({ detail: 'Set your Lichess username' }, { status: 400 }),
    })
    await expect(syncGames(client)).rejects.toThrow('Set your Lichess username')
  })

  it('saves settings via PUT /api/settings', async () => {
    const body = {
      lichess_username: 'someone',
      speeds: ['blitz' as const],
      rated: true,
      casual: false,
      initial_days: 90,
      initial_max_games: 200,
    }
    const fetchMock = vi.fn(async (req: Request) => Response.json(await req.json()))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(saveSettings(body, client)).resolves.toEqual(body)
    expect(fetchMock.mock.calls[0][0].method).toBe('PUT')
  })

  it('raises SyncInProgressError on 409', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => Response.json({ detail: 'A sync is already running' }, { status: 409 }),
    })
    await expect(syncGames(client)).rejects.toBeInstanceOf(SyncInProgressError)
    await expect(backfillGames(client)).rejects.toBeInstanceOf(SyncInProgressError)
  })

  it('backfills via POST /api/sync/backfill', async () => {
    const res = { results: [], total_games: 0 }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(res))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(backfillGames(client)).resolves.toEqual(res)
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/sync/backfill')
    expect(fetchMock.mock.calls[0][0].method).toBe('POST')
  })
})

describe('shouldAutoSync', () => {
  it('syncs only when configured and stale', () => {
    expect(shouldAutoSync(null)).toBe(false)
    expect(shouldAutoSync(status({}))).toBe(true)
    expect(shouldAutoSync(status({ stale: false, last_synced_at: '2026-12-19T10:00:00Z' }))).toBe(
      false,
    )
    expect(shouldAutoSync(status({ configured: false, stale: false }))).toBe(false)
    expect(shouldAutoSync(status({ configured: false, stale: true }))).toBe(false)
  })
})
