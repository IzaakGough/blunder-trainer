import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import { fetchPuzzles, reportPuzzle, restorePuzzle, uciSquares } from './puzzles'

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

  it('reports via PUT and restores via DELETE /api/puzzles/{id}/report', async () => {
    const report = { puzzle_id: 7, reported_at: null, report_reason: null }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(report))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await reportPuzzle(7, 'Ambiguous', client)
    const put = fetchMock.mock.calls[0][0]
    expect([put.method, put.url]).toEqual(['PUT', 'http://test/api/puzzles/7/report'])
    expect(await put.json()).toEqual({ reason: 'Ambiguous' })
    await reportPuzzle(7, undefined, client)
    expect(await fetchMock.mock.calls[1][0].json()).toEqual({ reason: null })
    await expect(restorePuzzle(7, client)).resolves.toEqual(report)
    const del = fetchMock.mock.calls[2][0]
    expect([del.method, del.url]).toEqual(['DELETE', 'http://test/api/puzzles/7/report'])
  })

  it('splits UCI moves into arrow squares', () => {
    expect(uciSquares('e2e4')).toEqual(['e2', 'e4'])
    expect(uciSquares('e7e8q')).toEqual(['e7', 'e8'])
  })
})
