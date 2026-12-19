import { api, type ApiClient } from './client'
import type { components } from './schema'

export type TrainingPuzzle = components['schemas']['TrainingPuzzle']
export type NextPuzzle = components['schemas']['NextPuzzle']
export type SessionProgress = components['schemas']['Progress']
export type AttemptResult = components['schemas']['AttemptIn']['result']
export type Attempt = components['schemas']['Attempt']
export type TrainingSettings = components['schemas']['TrainingSettingsBody']
export type LineStep = components['schemas']['LineStep']
export type AttemptMode = NonNullable<components['schemas']['AttemptIn']['mode']>

/** Next puzzle of today's session (puzzle null = session done) with progress.
 * `exclude` = the one just shown. */
export async function fetchNextPuzzle(
  exclude?: number,
  client: ApiClient = api,
): Promise<NextPuzzle> {
  const { data, error } = await client.GET('/api/train/next', {
    params: { query: exclude === undefined ? {} : { exclude } },
  })
  if (error || !data) throw new Error('Could not load the next puzzle')
  return data
}

/** A free-practice puzzle (any trainable one, weighted towards weak ones; puzzle null =
 * none). `exclude` = the one just shown. */
export async function fetchPracticePuzzle(
  exclude?: number,
  client: ApiClient = api,
): Promise<NextPuzzle> {
  const { data, error } = await client.GET('/api/train/practice', {
    params: { query: exclude === undefined ? {} : { exclude } },
  })
  if (error || !data) throw new Error('Could not load a practice puzzle')
  return data
}

/** Record an attempt; the server grades it and returns when the puzzle is next due. */
export async function recordAttempt(
  puzzleId: number,
  result: AttemptResult,
  timeTakenMs: number,
  opts: { hadAlternative?: boolean; mode?: AttemptMode } = {},
  client: ApiClient = api,
): Promise<Attempt> {
  const { data, error } = await client.POST('/api/puzzles/{puzzle_id}/attempts', {
    params: { path: { puzzle_id: puzzleId } },
    body: {
      result,
      time_taken_ms: Math.round(timeTakenMs),
      had_alternative: opts.hadAlternative ?? false,
      mode: opts.mode ?? 'session',
    },
  })
  if (error || !data) throw new Error('Could not record the attempt')
  return data
}

export async function fetchTrainingSettings(client: ApiClient = api): Promise<TrainingSettings> {
  const { data, error } = await client.GET('/api/settings/training')
  if (error || !data) throw new Error('Could not load training settings')
  return data
}

export async function saveTrainingSettings(
  body: TrainingSettings,
  client: ApiClient = api,
): Promise<TrainingSettings> {
  const { data, error } = await client.PUT('/api/settings/training', { body })
  if (error || !data) throw new Error('Could not save training settings')
  return data
}

/** "tomorrow", "in 4 days", "in 3 months"… for the reveal panel. */
export function formatDueIn(nextDue: string, now: Date = new Date()): string {
  const days = Math.round((new Date(nextDue).getTime() - now.getTime()) / 86_400_000)
  if (days <= 0) return 'today'
  if (days === 1) return 'tomorrow'
  if (days < 60) return `in ${days} days`
  if (days < 730) return `in ${Math.round(days / 30)} months`
  return `in ${Math.round(days / 365)} years`
}
