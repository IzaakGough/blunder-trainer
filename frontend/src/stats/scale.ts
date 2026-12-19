/** Pure helpers for the hand-rolled SVG charts on the stats page. */

/** Clean y-axis ticks from 0 to at least `max` (about `count` intervals, 1/2/5 steps;
 * whole-number steps with `integer`, for counts). */
export function niceTicks(max: number, count = 4, integer = false): number[] {
  if (!(max > 0)) return [0, 1]
  const raw = max / count
  const mag = 10 ** Math.floor(Math.log10(raw))
  const nice = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag
  const step = integer ? Math.max(1, Math.round(nice)) : nice
  const ticks: number[] = []
  for (let v = 0; v < max + step / 2; v += step) ticks.push(Number(v.toFixed(10)))
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step)
  return ticks
}

/** Indices of at most `max` evenly spread x-axis labels (always the first and last). */
export function labelIndices(n: number, max = 6): number[] {
  if (n <= max) return Array.from({ length: n }, (_, i) => i)
  const every = Math.ceil((n - 1) / (max - 1))
  const out: number[] = []
  for (let i = 0; i < n - 1; i += every) out.push(i)
  if (n - 1 - out[out.length - 1] < every / 2) out.pop()
  out.push(n - 1)
  return out
}

/** "7 Dec" (or "7 Dec 2025" with `year`) for an ISO date (YYYY-MM-DD), timezone-free. */
export function formatDay(iso: string, year = false): string {
  const [y, m, d] = iso.split('-').map(Number)
  const date = new Date(Date.UTC(y, m - 1, d))
  return date.toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    ...(year ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  })
}

/** Line segments that skip missing values: [[x, y], ...] runs between nulls. */
export function segments<T>(values: (T | null)[]): { i: number; v: T }[][] {
  const out: { i: number; v: T }[][] = []
  let run: { i: number; v: T }[] = []
  values.forEach((v, i) => {
    if (v === null) {
      if (run.length) out.push(run)
      run = []
    } else run.push({ i, v })
  })
  if (run.length) out.push(run)
  return out
}

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export const perGame = (v: number | null) => (v === null ? '–' : v.toFixed(1))
