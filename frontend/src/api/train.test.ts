import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'
import {
  fetchNextPuzzle,
  fetchPracticePuzzle,
  fetchTrainingSettings,
  formatDueIn,
  recordAttempt,
  saveTrainingSettings,
} from './train'

describe('train api', () => {
  it('fetches the next puzzle, excluding the current one', async () => {
    const body = { puzzle: null, kind: null, progress: { reviews_done: 0 } }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(body))
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: fetchMock,
    })
    await expect(fetchNextPuzzle(7, client)).resolves.toEqual(body)
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/train/next?exclude=7')
    await fetchNextPuzzle(undefined, client)
    expect(fetchMock.mock.calls[1][0].url).toBe('http://test/api/train/next')
  })

  it('fetches a practice puzzle', async () => {
    const body = { puzzle: null, kind: null, progress: { learned: 2 } }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(body))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(fetchPracticePuzzle(7, client)).resolves.toEqual(body)
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/train/practice?exclude=7')
  })

  it('posts an attempt', async () => {
    const saved = { id: 1, next_due: '2026-12-23T10:00:00Z' }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(saved, { status: 201 }))
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: fetchMock,
    })
    await expect(recordAttempt(7, 'revealed', 1234.6, {}, client)).resolves.toEqual(saved)
    const req = fetchMock.mock.calls[0][0]
    expect(req.method).toBe('POST')
    expect(req.url).toBe('http://test/api/puzzles/7/attempts')
    expect(await req.json()).toEqual({
      result: 'revealed',
      time_taken_ms: 1235,
      had_alternative: false,
      mode: 'session',
    })
    await recordAttempt(7, 'correct', 1, { mode: 'practice' }, client)
    expect((await fetchMock.mock.calls[1][0].json()).mode).toBe('practice')
  })

  it('throws on errors', async () => {
    const client = createApiClient({
      baseUrl: 'http://test',
      fetch: async () => new Response(null, { status: 500 }),
    })
    await expect(fetchNextPuzzle(undefined, client)).rejects.toThrow()
    await expect(recordAttempt(1, 'correct', 1, {}, client)).rejects.toThrow()
    await expect(fetchTrainingSettings(client)).rejects.toThrow()
    await expect(
      saveTrainingSettings({ new_per_day: 1, timezone: 'UTC', retire_after_days: 120 }, client),
    ).rejects.toThrow()
  })
})

describe('train api extras', () => {
  it('sends had_alternative', async () => {
    const fetchMock = vi.fn(async (_req: Request) => Response.json({}, { status: 201 }))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await recordAttempt(7, 'correct', 5000, { hadAlternative: true }, client)
    expect(await fetchMock.mock.calls[0][0].json()).toEqual({
      result: 'correct',
      time_taken_ms: 5000,
      had_alternative: true,
      mode: 'session',
    })
  })

  it('loads and saves training settings', async () => {
    const body = { new_per_day: 5, timezone: 'Europe/Paris', retire_after_days: 120 }
    const fetchMock = vi.fn(async (_req: Request) => Response.json(body))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(fetchTrainingSettings(client)).resolves.toEqual(body)
    await expect(saveTrainingSettings(body, client)).resolves.toEqual(body)
    const put = fetchMock.mock.calls[1][0]
    expect([put.method, put.url]).toEqual(['PUT', 'http://test/api/settings/training'])
    expect(await put.json()).toEqual(body)
  })

  it('formats when a puzzle is next due', () => {
    const now = new Date('2026-12-19T12:00:00Z')
    const at = (days: number) => new Date(now.getTime() + days * 86_400_000).toISOString()
    expect(formatDueIn(at(0.2), now)).toBe('today')
    expect(formatDueIn(at(1), now)).toBe('tomorrow')
    expect(formatDueIn(at(4), now)).toBe('in 4 days')
    expect(formatDueIn(at(90), now)).toBe('in 3 months')
    expect(formatDueIn(at(800), now)).toBe('in 2 years')
  })
})
