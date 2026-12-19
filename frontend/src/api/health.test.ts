import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import { fetchHealth } from './health'

describe('fetchHealth', () => {
  it('calls GET /api/health through the generated client', async () => {
    const fetchMock = vi.fn(async (_req: Request) =>
      Response.json({ status: 'ok', database: 'connected' }),
    )
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })

    await expect(fetchHealth(client)).resolves.toEqual({ status: 'ok', database: 'connected' })
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/health')
  })

  it('throws on a non-2xx response', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => new Response('nope', { status: 503 }),
    })
    await expect(fetchHealth(client)).rejects.toThrow('API unreachable')
  })
})
