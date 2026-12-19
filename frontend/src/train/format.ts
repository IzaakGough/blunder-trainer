const DAY = 24 * 60 * 60 * 1000

/** "today", "yesterday", "3 days ago", "2 weeks ago", "5 months ago", "last year", ... */
export function relativeDate(iso: string, now: number = Date.now()): string {
  const days = Math.round((Date.parse(iso) - now) / DAY) // negative = past
  const rtf = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
  const ago = -days
  if (ago < 7) return rtf.format(days, 'day')
  if (ago < 30) return rtf.format(-Math.floor(ago / 7), 'week')
  if (ago < 365) return rtf.format(-Math.max(1, Math.floor(ago / 30)), 'month')
  return rtf.format(-Math.floor(ago / 365), 'year')
}

/** Lichess-style clock: "180+2" -> "3+2"; correspondence ("-") stays as is. */
export function formatTimeControl(tc: string): string {
  const m = /^(\d+)\+(\d+)$/.exec(tc)
  if (!m) return tc
  const minutes = Number(m[1]) / 60
  return `${Number.isInteger(minutes) ? minutes : minutes.toFixed(1).replace(/\.0$/, '')}+${m[2]}`
}

/** Win% as a bare number, as in "win% 62 → 18". */
export const winPct = (n: number) => String(Math.round(n))

/** SAN moves from `fen` with move numbers: "4. Rd8+ Rxd8 5. Rxd8#" / "4... Qxe5 5. Kd1". */
export function formatLine(fen: string, sans: string[]): string {
  const fields = fen.split(' ')
  let white = fields[1] !== 'b'
  let n = Number(fields[5]) || 1
  const out: string[] = []
  sans.forEach((san, i) => {
    if (white) out.push(`${n}. ${san}`)
    else out.push(i === 0 ? `${n}... ${san}` : san)
    if (!white) n++
    white = !white
  })
  return out.join(' ')
}
