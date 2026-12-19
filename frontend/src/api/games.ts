import { api, type ApiClient } from './client'
import type { components } from './schema'

export type GameSummary = components['schemas']['GameSummary']
export type GamesPage = components['schemas']['GamesPage']
export type SyncResponse = components['schemas']['SyncResponse']
export type ImportSettings = components['schemas']['ImportSettingsBody']
export type Speed = ImportSettings['speeds'][number]

function detail(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  return typeof d === 'string' ? d : fallback
}

export async function fetchGames(client: ApiClient = api): Promise<GamesPage> {
  const { data, error } = await client.GET('/api/games')
  if (error || !data) throw new Error('Could not load games')
  return data
}

export async function syncGames(client: ApiClient = api): Promise<SyncResponse> {
  const { data, error } = await client.POST('/api/sync')
  if (error || !data) throw new Error(detail(error, 'Sync failed'))
  return data
}

export async function fetchSettings(client: ApiClient = api): Promise<ImportSettings> {
  const { data, error } = await client.GET('/api/settings')
  if (error || !data) throw new Error('Could not load settings')
  return data
}

export async function saveSettings(
  body: ImportSettings,
  client: ApiClient = api,
): Promise<ImportSettings> {
  const { data, error } = await client.PUT('/api/settings', { body })
  if (error || !data) throw new Error('Could not save settings')
  return data
}
