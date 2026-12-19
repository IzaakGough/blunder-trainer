import { useState } from 'react'
import { reportPuzzle, type PuzzleReport } from './api/puzzles'

const REPORT_REASONS = ['Wrong solution', 'Not a real tactic', 'Ambiguous'] as const

/** "Report bad puzzle": one click opens quick reasons; one more click reports (optionally
 * with a typed reason). Reported puzzles are hidden from training (restore on /review). */
export function ReportPuzzle({
  puzzleId,
  onReported,
}: {
  puzzleId: number
  onReported: (report: PuzzleReport) => void
}) {
  const [open, setOpen] = useState(false)
  const [other, setOther] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)

  const submit = (reason?: string) => {
    setBusy(true)
    setError(false)
    reportPuzzle(puzzleId, reason?.trim() || undefined)
      .then(onReported)
      .catch(() => setError(true))
      .finally(() => setBusy(false))
  }

  if (!open) {
    return (
      <button type="button" className="report-open" onClick={() => setOpen(true)}>
        Report bad puzzle
      </button>
    )
  }
  return (
    <div className="report-puzzle" role="group" aria-label="Report bad puzzle">
      <span>Report as:</span>
      {REPORT_REASONS.map((r) => (
        <button key={r} type="button" disabled={busy} onClick={() => submit(r)}>
          {r}
        </button>
      ))}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          submit(other)
        }}
      >
        <input
          aria-label="Other reason"
          placeholder="Other reason (optional)"
          maxLength={500}
          value={other}
          onChange={(e) => setOther(e.target.value)}
        />
        <button type="submit" disabled={busy}>
          Report
        </button>
      </form>
      <button type="button" disabled={busy} onClick={() => setOpen(false)}>
        Cancel
      </button>
      {error && <p className="error">Could not report this puzzle.</p>}
    </div>
  )
}
