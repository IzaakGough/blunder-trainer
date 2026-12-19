import { api, type ApiClient } from './client'
import type { components } from './schema'

export type TrainingPuzzle = components['schemas']['TrainingPuzzle']
export type AttemptResult = components['schemas']['AttemptIn']['result']

/** The next puzzle to train (null when there are none). `exclude` = the one just shown. */
export async function fetchNextPuzzle(
  exclude?: number,
  client: ApiClient = api,
): Promise<TrainingPuzzle | null> {
  const { data, error } = await client.GET('/api/train/next', {
    params: { query: exclude === undefined ? {} : { exclude } },
  })
  if (error || !data) throw new Error('Could not load the next puzzle')
  return data.puzzle
}

export async function recordAttempt(
  puzzleId: number,
  result: AttemptResult,
  timeTakenMs: number,
  client: ApiClient = api,
): Promise<void> {
  const { response } = await client.POST('/api/puzzles/{puzzle_id}/attempts', {
    params: { path: { puzzle_id: puzzleId } },
    body: { result, time_taken_ms: Math.round(timeTakenMs) },
  })
  if (!response.ok) throw new Error('Could not record the attempt')
}
