import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import { fetchNextPuzzle, recordAttempt } from './train'

describe('train api', () => {
  it('fetches the next puzzle, excluding the current one', async () => {
    const fetchMock = vi.fn(async (_req: Request) => Response.json({ puzzle: null }))
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: fetchMock,
    })
    await expect(fetchNextPuzzle(7, client)).resolves.toBeNull()
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/train/next?exclude=7')
    await fetchNextPuzzle(undefined, client)
    expect(fetchMock.mock.calls[1][0].url).toBe('http://test/api/train/next')
  })

  it('posts an attempt', async () => {
    const fetchMock = vi.fn(async (_req: Request) => Response.json({}, { status: 201 }))
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: fetchMock,
    })
    await recordAttempt(7, 'revealed', 1234.6, client)
    const req = fetchMock.mock.calls[0][0]
    expect(req.method).toBe('POST')
    expect(req.url).toBe('http://test/api/puzzles/7/attempts')
    expect(await req.json()).toEqual({
      result: 'revealed',
      time_taken_ms: 1235,
    })
  })

  it('throws on errors', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => new Response(null, { status: 500 }),
    })
    await expect(fetchNextPuzzle(undefined, client)).rejects.toThrow()
    await expect(recordAttempt(1, 'correct', 1, client)).rejects.toThrow()
  })
})
