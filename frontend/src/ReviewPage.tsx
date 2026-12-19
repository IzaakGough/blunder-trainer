import { useEffect, useState } from 'react'
import { Chessboard } from 'react-chessboard'
import {
  fetchPuzzles,
  restorePuzzle,
  uciSquares,
  type PuzzleSummary,
  type PuzzleType,
  type PuzzlesPage,
} from './api/puzzles'

const TYPE_LABELS: Record<PuzzleType, string> = {
  blunder: 'Blunder',
  missed_opportunity: 'Missed opportunity',
}

const PLAYED_COLOR = 'rgba(198, 40, 40, 0.8)'
const BEST_COLOR = 'rgba(46, 125, 50, 0.8)'

const pct = (n: number) => `${Math.round(n)}%`

/** Hidden page (`/review`, not linked from the main UI) to eyeball detector output. */
export function ReviewPage() {
  const [filter, setFilter] = useState<PuzzleType | ''>('')
  const [page, setPage] = useState<PuzzlesPage | null>(null)
  const [reportedOnly, setReportedOnly] = useState(false)
  const [error, setError] = useState(false)

  useEffect(() => {
    let live = true
    fetchPuzzles({
      type: filter || undefined,
      ...(reportedOnly ? { reported: true } : {}),
      limit: 500,
    })
      .then((p) => live && (setPage(p), setError(false)))
      .catch(() => live && setError(true))
    return () => {
      live = false
    }
  }, [filter, reportedOnly])

  // Restored: unflag the card (or drop it from the "reported only" list).
  const onRestored = (id: number) =>
    setPage((cur) => {
      if (!cur) return cur
      if (reportedOnly) {
        return { ...cur, total: cur.total - 1, items: cur.items.filter((p) => p.id !== id) }
      }
      const items = cur.items.map((p) =>
        p.id === id ? { ...p, reported_at: null, report_reason: null } : p,
      )
      return { ...cur, items }
    })

  return (
    <section className="review">
      <h2>Puzzle review</h2>
      <div className="toolbar">
        <label>
          Type{' '}
          <select value={filter} onChange={(e) => setFilter(e.target.value as PuzzleType | '')}>
            <option value="">All</option>
            <option value="blunder">{TYPE_LABELS.blunder}</option>
            <option value="missed_opportunity">{TYPE_LABELS.missed_opportunity}</option>
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={reportedOnly}
            onChange={(e) => setReportedOnly(e.target.checked)}
          />{' '}
          Reported only
        </label>
        {page && (
          <span className="muted">
            {page.total} puzzles · detector v{page.detector_version}
          </span>
        )}
      </div>
      {error && <p className="error">Could not load puzzles.</p>}
      {page && page.items.length === 0 && (
        <p>{reportedOnly ? 'No reported puzzles.' : 'No puzzles yet.'}</p>
      )}
      <ul className="puzzle-list">
        {page?.items.map((p) => (
          <PuzzleCard key={p.id} puzzle={p} onRestored={onRestored} />
        ))}
      </ul>
    </section>
  )
}

function PuzzleCard({
  puzzle: p,
  onRestored,
}: {
  puzzle: PuzzleSummary
  onRestored: (id: number) => void
}) {
  const [restoreError, setRestoreError] = useState(false)
  const [playedFrom, playedTo] = uciSquares(p.played_move_uci)
  const [bestFrom, bestTo] = uciSquares(p.best_move_uci)
  const moveNo = Math.ceil(p.ply / 2)
  const dots = p.my_color === 'white' ? '.' : '...'
  return (
    <li
      className="puzzle-card"
      aria-label={`Puzzle ${p.id}`}
      data-reported={p.reported_at ? 'true' : undefined}
    >
      <div className="puzzle-board">
        <Chessboard
          options={{
            id: `review-${p.id}`,
            position: p.fen,
            boardOrientation: p.my_color,
            allowDragging: false,
            showNotation: false,
            arrows: [
              { startSquare: playedFrom, endSquare: playedTo, color: PLAYED_COLOR },
              { startSquare: bestFrom, endSquare: bestTo, color: BEST_COLOR },
            ],
          }}
        />
      </div>
      <dl>
        <dt>Type</dt>
        <dd data-type={p.type}>{TYPE_LABELS[p.type]}</dd>
        <dt>Played</dt>
        <dd>
          {moveNo}
          {dots} {p.played_move_san} ({pct(p.win_before)} → {pct(p.win_after_played)})
        </dd>
        <dt>Best</dt>
        <dd>
          {p.best_move_san} ({pct(p.win_after_best)})
        </dd>
        <dt>Game</dt>
        <dd>
          vs {p.opponent_name} · {p.time_control} · {new Date(p.played_at).toLocaleDateString()}{' '}
          · <a href={p.lichess_url}>Lichess</a>
        </dd>
        {p.reported_at && (
          <>
            <dt>Reported</dt>
            <dd className="report-flag">
              {new Date(p.reported_at).toLocaleDateString()}
              {p.report_reason ? `: ${p.report_reason}` : ''}{' '}
              <button
                type="button"
                onClick={() =>
                  restorePuzzle(p.id)
                    .then(() => onRestored(p.id))
                    .catch(() => setRestoreError(true))
                }
              >
                Restore
              </button>
              {restoreError && <span className="error"> Could not restore.</span>}
            </dd>
          </>
        )}
      </dl>
    </li>
  )
}
