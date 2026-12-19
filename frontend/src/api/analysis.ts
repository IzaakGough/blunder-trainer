import { api, type ApiClient } from './client'
import type { components } from './schema'

export type AnalysisProgress = components['schemas']['AnalysisProgress']
export type AnalysisStatus = NonNullable<components['schemas']['GameSummary']['analysis_status']>

export async function fetchAnalysisProgress(client: ApiClient = api): Promise<AnalysisProgress> {
  const { data, error } = await client.GET('/api/analysis/progress')
  if (error || !data) throw new Error('Could not load analysis progress')
  return data
}

export async function retryFailedAnalysis(client: ApiClient = api): Promise<AnalysisProgress> {
  const { data, error } = await client.POST('/api/analysis/retry')
  if (error || !data) throw new Error('Could not retry failed analyses')
  return data
}

/** Jobs still queued or in progress, i.e. whether the UI should keep polling. */
export function analysisInFlight(p: AnalysisProgress | null): boolean {
  return p != null && p.pending + p.running > 0
}
