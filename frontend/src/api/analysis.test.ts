import { describe, expect, it, vi } from 'vitest'
import { analysisInFlight, fetchAnalysisProgress, retryFailedAnalysis } from './analysis'
import { createApiClient } from './client'

const progress = { total_games: 3, analysed: 1, pending: 1, running: 1, failed: 0 }

describe('analysis api', () => {
  it('reads progress via GET /api/analysis/progress', async () => {
    const fetchMock = vi.fn(async (_req: Request) => Response.json(progress))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await expect(fetchAnalysisProgress(client)).resolves.toEqual(progress)
    expect(fetchMock.mock.calls[0][0].url).toBe('http://test/api/analysis/progress')
  })

  it('retries failed jobs via POST /api/analysis/retry', async () => {
    const fetchMock = vi.fn(async (_req: Request) => Response.json(progress))
    const client = createApiClient({ baseUrl: 'http://test', fetch: fetchMock })
    await retryFailedAnalysis(client)
    expect(fetchMock.mock.calls[0][0].method).toBe('POST')
  })

  it('knows when analysis is still in flight', () => {
    expect(analysisInFlight(null)).toBe(false)
    expect(analysisInFlight(progress)).toBe(true)
    expect(analysisInFlight({ ...progress, pending: 0, running: 0 })).toBe(false)
  })
})
