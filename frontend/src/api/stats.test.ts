import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import { fetchStats } from './stats'

describe('stats api', () => {
  it('loads GET /api/stats', async () => {
    const body = { timezone: 'Europe/London' }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(body))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(fetchStats(client)).resolves.toEqual(body)
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/stats')
  })

  it('throws when the request fails', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => new Response(null, { status: 500 }),
    })
    await expect(fetchStats(client)).rejects.toThrow('Could not load stats')
  })
})
