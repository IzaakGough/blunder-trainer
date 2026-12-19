import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import { fetchPuzzles, uciSquares } from './puzzles'

describe('puzzles api', () => {
  it('lists puzzles via GET /api/puzzles with filters', async () => {
    const page = { total: 0, detector_version: 1, items: [] }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(page))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(fetchPuzzles({ type: 'blunder', limit: 5 }, client)).resolves.toEqual(page)
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/puzzles?type=blunder&limit=5')
  })

  it('throws when the request fails', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => new Response(null, { status: 500 }),
    })
    await expect(fetchPuzzles({}, client)).rejects.toThrow('Could not load puzzles')
  })

  it('splits UCI moves into arrow squares', () => {
    expect(uciSquares('e2e4')).toEqual(['e2', 'e4'])
    expect(uciSquares('e7e8q')).toEqual(['e7', 'e8'])
  })
})
