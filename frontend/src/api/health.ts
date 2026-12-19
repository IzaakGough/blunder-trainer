import { api, type ApiClient } from './client'
import type { components } from './schema'

export type Health = components['schemas']['HealthResponse']

export async function fetchHealth(client: ApiClient = api): Promise<Health> {
  const { data, error } = await client.GET('/api/health')
  if (error || !data) throw new Error('API unreachable')
  return data
}
