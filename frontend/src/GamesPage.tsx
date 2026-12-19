import { useCallback, useEffect, useState } from 'react'
import {
  analysisInFlight,
  fetchAnalysisProgress,
  retryFailedAnalysis,
  type AnalysisProgress,
  type AnalysisStatus,
} from './api/analysis'
import { fetchGames, syncGames, type GamesPage as Page } from './api/games'

const SOURCE_LABELS: Record<string, string> = { lichess: 'Lichess' }

type SyncState =
  | { kind: 'idle' }
  | { kind: 'syncing' }
  | { kind: 'done'; imported: number }
  | { kind: 'error'; message: string }

const OUTCOME_LABELS: Record<string, string> = { win: 'Won', loss: 'Lost', draw: 'Draw' }

const ANALYSIS_LABELS: Record<AnalysisStatus, string> = {
  pending: 'Queued',
  running: 'Analysing…',
  done: 'Analysed',
  failed: 'Failed',
}

export const POLL_MS = 3000

export function GamesPage({ pollMs = POLL_MS }: { pollMs?: number }) {
  const [page, setPage] = useState<Page | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [sync, setSync] = useState<SyncState>({ kind: 'idle' })
  const [progress, setProgress] = useState<AnalysisProgress | null>(null)

  const refresh = useCallback(
    () =>
      Promise.allSettled([fetchGames(), fetchAnalysisProgress()]).then(([games, prog]) => {
        if (games.status === 'fulfilled') {
          setPage(games.value)
          setLoadError(false)
        } else {
          setLoadError(true)
        }
        if (prog.status === 'fulfilled') setProgress(prog.value)
      }),
    [],
  )

  useEffect(() => {
    void refresh()
  }, [refresh])

  // Poll while jobs are queued or running, so progress and per-game status update live.
  const inFlight = analysisInFlight(progress)
  useEffect(() => {
    if (!inFlight) return
    const id = setInterval(() => void refresh(), pollMs)
    return () => clearInterval(id)
  }, [inFlight, pollMs, refresh])

  async function onSync() {
    setSync({ kind: 'syncing' })
    try {
      const res = await syncGames()
      setSync({ kind: 'done', imported: res.results.reduce((n, r) => n + r.imported, 0) })
      await refresh()
    } catch (e) {
      setSync({ kind: 'error', message: e instanceof Error ? e.message : 'Sync failed' })
    }
  }

  async function onRetry() {
    try {
      setProgress(await retryFailedAnalysis())
      await refresh()
    } catch {
      // The next refresh shows the real state.
    }
  }

  return (
    <section>
      <div className="toolbar">
        <h2>Games</h2>
        <button type="button" onClick={onSync} disabled={sync.kind === 'syncing'}>
          {sync.kind === 'syncing' ? 'Syncing…' : 'Sync'}
        </button>
      </div>
      {sync.kind === 'done' && (
        <p role="status">
          Imported {sync.imported} new game{sync.imported === 1 ? '' : 's'}
        </p>
      )}
      {sync.kind === 'error' && (
        <p role="alert" className="error">
          {sync.message}
        </p>
      )}
      {loadError && (
        <p role="alert" className="error">
          Could not load games
        </p>
      )}
      {progress && progress.total_games > 0 && (
        <div className="analysis-progress">
          <span aria-label="Analysis progress">
            {progress.analysed} / {progress.total_games} analysed
          </span>
          <progress value={progress.analysed} max={progress.total_games} />
          {inFlight && (
            <span className="muted">
              {progress.running > 0 && ` ${progress.running} running,`} {progress.pending} queued
            </span>
          )}
          {progress.failed > 0 && (
            <>
              <span className="error"> {progress.failed} failed</span>
              <button type="button" onClick={onRetry}>
                Retry failed
              </button>
            </>
          )}
        </div>
      )}
      {page && page.items.length === 0 && <p>No games yet. Press Sync to import.</p>}
      {page && page.items.length > 0 && (
        <table className="games">
          <thead>
            <tr>
              <th>Date</th>
              <th>Opponent</th>
              <th>Result</th>
              <th>Time control</th>
              <th>Analysis</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {page.items.map((g) => (
              <tr key={g.id}>
                <td>{new Date(g.played_at).toLocaleDateString()}</td>
                <td>
                  {g.opponent_name}
                  {g.opponent_rating != null && ` (${g.opponent_rating})`}
                  <span className="muted"> as {g.my_color}</span>
                </td>
                <td data-outcome={g.outcome}>{OUTCOME_LABELS[g.outcome] ?? g.outcome}</td>
                <td>
                  {g.time_control} {g.speed}
                  {!g.rated && <span className="muted"> casual</span>}
                </td>
                <td data-analysis={g.analysis_status ?? 'none'}>
                  {g.analysis_status ? ANALYSIS_LABELS[g.analysis_status] : '—'}
                </td>
                <td>
                  <a href={g.url} target="_blank" rel="noreferrer">
                    {SOURCE_LABELS[g.source] ?? g.source}
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {page && page.total > page.items.length && (
        <p className="muted">
          Showing {page.items.length} of {page.total}
        </p>
      )}
    </section>
  )
}
