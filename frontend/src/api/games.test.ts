import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import { fetchGames, saveSettings, syncGames } from './games'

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
})
