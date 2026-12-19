import { api, type ApiClient } from './client'
import type { components } from './schema'

export type GameSummary = components['schemas']['GameSummary']
export type GamesPage = components['schemas']['GamesPage']
export type SyncResponse = components['schemas']['SyncResponse']
export type BackfillResponse = components['schemas']['BackfillResponse']
export type SyncStatus = components['schemas']['SyncStatus']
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

/** Another sync or backfill is running (HTTP 409), e.g. in another tab. */
export class SyncInProgressError extends Error {
  constructor(message = 'A sync is already running') {
    super(message)
    this.name = 'SyncInProgressError'
  }
}

function syncError(error: unknown, status: number, fallback: string): Error {
  if (status === 409) return new SyncInProgressError(detail(error, 'A sync is already running'))
  return new Error(detail(error, fallback))
}

export async function syncGames(client: ApiClient = api): Promise<SyncResponse> {
  const { data, error, response } = await client.POST('/api/sync')
  if (error || !data) throw syncError(error, response.status, 'Sync failed')
  return data
}

export async function backfillGames(client: ApiClient = api): Promise<BackfillResponse> {
  const { data, error, response } = await client.POST('/api/sync/backfill')
  if (error || !data) throw syncError(error, response.status, 'Import of older games failed')
  return data
}

export async function fetchSyncStatus(client: ApiClient = api): Promise<SyncStatus> {
  const { data, error } = await client.GET('/api/sync/status')
  if (error || !data) throw new Error('Could not load sync status')
  return data
}

/** Auto-sync on app open only if a source is configured and the last sync is stale
 * (the server judges staleness against AUTO_SYNC_STALE_MINUTES, by its own clock). */
export function shouldAutoSync(status: SyncStatus | null): boolean {
  return status != null && status.configured && status.stale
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
