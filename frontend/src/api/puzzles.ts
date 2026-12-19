import { api, type ApiClient } from './client'
import type { components } from './schema'

export type PuzzleSummary = components['schemas']['PuzzleSummary']
export type PuzzlesPage = components['schemas']['PuzzlesPage']
export type PuzzleType = PuzzleSummary['type']

export async function fetchPuzzles(
  query: { type?: PuzzleType; limit?: number; offset?: number } = {},
  client: ApiClient = api,
): Promise<PuzzlesPage> {
  const { data, error } = await client.GET('/api/puzzles', { params: { query } })
  if (error || !data) throw new Error('Could not load puzzles')
  return data
}

/** UCI move -> board arrow squares, e.g. "e7e8q" -> ["e7", "e8"]. */
export function uciSquares(uci: string): [string, string] {
  return [uci.slice(0, 2), uci.slice(2, 4)]
}
