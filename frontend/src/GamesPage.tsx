import { useEffect, useState } from 'react'
import { fetchGames, syncGames, type GamesPage as Page } from './api/games'

const SOURCE_LABELS: Record<string, string> = { lichess: 'Lichess' }

type SyncState =
  | { kind: 'idle' }
  | { kind: 'syncing' }
  | { kind: 'done'; imported: number }
  | { kind: 'error'; message: string }

const OUTCOME_LABELS: Record<string, string> = { win: 'Won', loss: 'Lost', draw: 'Draw' }

export function GamesPage() {
  const [page, setPage] = useState<Page | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [sync, setSync] = useState<SyncState>({ kind: 'idle' })

  useEffect(() => {
    let cancelled = false
    fetchGames()
      .then((p) => !cancelled && setPage(p))
      .catch(() => !cancelled && setLoadError(true))
    return () => {
      cancelled = true
    }
  }, [])

  async function onSync() {
    setSync({ kind: 'syncing' })
    try {
      const res = await syncGames()
      setSync({ kind: 'done', imported: res.results.reduce((n, r) => n + r.imported, 0) })
      try {
        setPage(await fetchGames())
        setLoadError(false)
      } catch {
        setLoadError(true)
      }
    } catch (e) {
      setSync({ kind: 'error', message: e instanceof Error ? e.message : 'Sync failed' })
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
      {page && page.items.length === 0 && <p>No games yet. Press Sync to import.</p>}
      {page && page.items.length > 0 && (
        <table className="games">
          <thead>
            <tr>
              <th>Date</th>
              <th>Opponent</th>
              <th>Result</th>
              <th>Time control</th>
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
