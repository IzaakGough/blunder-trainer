import { api, type ApiClient } from './client'
import type { components } from './schema'

export type PuzzleSummary = components['schemas']['PuzzleSummary']
export type PuzzlesPage = components['schemas']['PuzzlesPage']
export type PuzzleType = PuzzleSummary['type']
export type PuzzleReport = components['schemas']['PuzzleReport']

export async function fetchPuzzles(
  query: { type?: PuzzleType; reported?: boolean; limit?: number; offset?: number } = {},
  client: ApiClient = api,
): Promise<PuzzlesPage> {
  const { data, error } = await client.GET('/api/puzzles', { params: { query } })
  if (error || !data) throw new Error('Could not load puzzles')
  return data
}

/** Report a bad puzzle (optional short reason): hides it from training until restored. */
export async function reportPuzzle(
  puzzleId: number,
  reason?: string,
  client: ApiClient = api,
): Promise<PuzzleReport> {
  const { data, error } = await client.PUT('/api/puzzles/{puzzle_id}/report', {
    params: { path: { puzzle_id: puzzleId } },
    body: { reason: reason || null },
  })
  if (error || !data) throw new Error('Could not report the puzzle')
  return data
}

/** Clear a report: the puzzle returns to training with its schedule intact. */
export async function restorePuzzle(
  puzzleId: number,
  client: ApiClient = api,
): Promise<PuzzleReport> {
  const { data, error } = await client.DELETE('/api/puzzles/{puzzle_id}/report', {
    params: { path: { puzzle_id: puzzleId } },
  })
  if (error || !data) throw new Error('Could not restore the puzzle')
  return data
}

/** UCI move -> board arrow squares, e.g. "e7e8q" -> ["e7", "e8"]. */
export function uciSquares(uci: string): [string, string] {
  return [uci.slice(0, 2), uci.slice(2, 4)]
}
