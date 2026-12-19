import { useCallback, useEffect, useRef, useState } from 'react'
import {
  analysisInFlight,
  fetchAnalysisProgress,
  retryFailedAnalysis,
  type AnalysisProgress,
  type AnalysisStatus,
} from './api/analysis'
import {
  backfillGames,
  fetchGames,
  fetchSyncStatus,
  shouldAutoSync,
  SyncInProgressError,
  syncGames,
  type GamesPage as Page,
} from './api/games'

const SOURCE_LABELS: Record<string, string> = { lichess: 'Lichess' }

// `auto`: started by opening the app (shown subtly) rather than by the Sync button.
type SyncState =
  | { kind: 'idle' }
  | { kind: 'syncing'; auto: boolean }
  | { kind: 'done'; imported: number; auto: boolean }
  | { kind: 'error'; message: string; auto: boolean }

type BackfillState =
  | { kind: 'idle' }
  | { kind: 'running' }
  | { kind: 'done'; imported: number; more: boolean }
  | { kind: 'error'; message: string }

const OUTCOME_LABELS: Record<string, string> = { win: 'Won', loss: 'Lost', draw: 'Draw' }

const ANALYSIS_LABELS: Record<AnalysisStatus, string> = {
  pending: 'Queued',
  running: 'Analysing…',
  done: 'Analysed',
  failed: 'Failed',
}

export const POLL_MS = 3000

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function GamesPage({
  pollMs = POLL_MS,
  autoSync = true,
}: {
  pollMs?: number
  /** Sync on open if the last sync is stale (see `shouldAutoSync`). */
  autoSync?: boolean
}) {
  const [page, setPage] = useState<Page | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [sync, setSync] = useState<SyncState>({ kind: 'idle' })
  const [progress, setProgress] = useState<AnalysisProgress | null>(null)
  const [backfill, setBackfill] = useState<BackfillState>({ kind: 'idle' })
  const autoSyncStarted = useRef(false)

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

  const runSync = useCallback(
    async (auto: boolean) => {
      setSync({ kind: 'syncing', auto })
      try {
        const res = await syncGames()
        const imported = res.results.reduce((n, r) => n + r.imported, 0)
        setSync({ kind: 'done', imported, auto })
        await refresh()
      } catch (e) {
        if (auto && e instanceof SyncInProgressError) {
          // Someone else (another tab) is already syncing; nothing to report.
          setSync({ kind: 'idle' })
          return
        }
        setSync({ kind: 'error', message: e instanceof Error ? e.message : 'Sync failed', auto })
      }
    },
    [refresh],
  )

  // Auto-sync once on open, in the background: the page renders and stays usable meanwhile.
  useEffect(() => {
    if (!autoSync || autoSyncStarted.current) return
    autoSyncStarted.current = true
    void (async () => {
      try {
        if (!shouldAutoSync(await fetchSyncStatus())) return
      } catch {
        return
      }
      await runSync(true)
    })()
  }, [autoSync, runSync])

  async function onBackfill() {
    setBackfill({ kind: 'running' })
    try {
      const res = await backfillGames()
      setBackfill({
        kind: 'done',
        imported: res.results.reduce((n, r) => n + r.imported, 0),
        more: res.results.some((r) => r.more_remaining),
      })
      await refresh()
    } catch (e) {
      setBackfill({
        kind: 'error',
        message: e instanceof Error ? e.message : 'Import of older games failed',
      })
    }
  }

  const busy = sync.kind === 'syncing' || backfill.kind === 'running'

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
        <button type="button" onClick={() => void runSync(false)} disabled={busy}>
          {sync.kind === 'syncing' && !sync.auto ? 'Syncing…' : 'Sync'}
        </button>
        <button type="button" onClick={onBackfill} disabled={busy}>
          {backfill.kind === 'running' ? 'Importing older games…' : 'Import older games'}
        </button>
        {sync.kind === 'syncing' && sync.auto && (
          <span role="status" className="muted">
            Checking for new games…
          </span>
        )}
      </div>
      {sync.kind === 'done' && !sync.auto && (
        <p role="status">Imported {plural(sync.imported, 'new game')}</p>
      )}
      {sync.kind === 'done' && sync.auto && sync.imported > 0 && (
        <p role="status" className="muted">
          Synced {plural(sync.imported, 'new game')}
        </p>
      )}
      {sync.kind === 'error' && !sync.auto && (
        <p role="alert" className="error">
          {sync.message}
        </p>
      )}
      {sync.kind === 'error' && sync.auto && (
        <p role="status" className="muted">
          Auto-sync failed: {sync.message}
        </p>
      )}
      {backfill.kind === 'done' && (
        <p role="status">
          Imported {plural(backfill.imported, 'older game')}.{' '}
          {backfill.more
            ? 'More history likely remains: click again to import more.'
            : 'No older games left to import.'}
        </p>
      )}
      {backfill.kind === 'error' && (
        <p role="alert" className="error">
          {backfill.message}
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
