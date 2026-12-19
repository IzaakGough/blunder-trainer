import { api, type ApiClient } from './client'
import type { components } from './schema'

export type Stats = components['schemas']['StatsOut']
export type PracticeStats = components['schemas']['PracticeStatsOut']
export type BlunderRate = components['schemas']['BlunderRate']
export type WeekBlunders = components['schemas']['WeekBlunders']
export type WeekCount = components['schemas']['WeekCountOut']

export async function fetchStats(client: ApiClient = api): Promise<Stats> {
  const { data, error } = await client.GET('/api/stats')
  if (error || !data) throw new Error('Could not load stats')
  return data
}
