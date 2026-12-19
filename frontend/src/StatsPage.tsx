import { useEffect, useState } from 'react'
import { fetchStats, type BlunderRate, type Stats } from './api/stats'
import { perGame, plural } from './stats/scale'
import { TimeChart } from './stats/TimeChart'

const LABELS: Record<string, string> = {
  opening: 'Opening',
  middlegame: 'Middlegame',
  endgame: 'Endgame',
  bullet: 'Bullet',
  blitz: 'Blitz',
  rapid: 'Rapid',
  classical: 'Classical',
  correspondence: 'Correspondence',
  white: 'White',
  black: 'Black',
}

export function StatsPage() {
  const [state, setState] = useState<
    { kind: 'loading' } | { kind: 'error' } | { kind: 'ok'; stats: Stats }
  >({ kind: 'loading' })

  useEffect(() => {
    let live = true
    fetchStats()
      .then((stats) => live && setState({ kind: 'ok', stats }))
      .catch(() => live && setState({ kind: 'error' }))
    return () => {
      live = false
    }
  }, [])

  if (state.kind === 'loading') return <p className="muted">Loading stats…</p>
  if (state.kind === 'error') return <p className="error">Could not load stats.</p>
  const { practice, games, repeat_mistakes } = state.stats
  return (
    <section className="stats viz-root" aria-label="Stats">
      <PracticeTiles practice={practice} />

      <h2>Blunders per game</h2>
      <p className="muted subtitle">
        From game analysis: my moves that lost ≥ {games.blunder_threshold}% win chance vs the
        engine's best, per analysed game, by week.
      </p>
      {games.games_analysed === 0 ? (
        <p className="empty">
          No analysed games yet. Import games and let the analysis worker run.
        </p>
      ) : (
        <>
          <TimeChart
            label="Blunders per game by week"
            kind="line"
            valueName="Blunders per game"
            format={(v) => v.toFixed(2)}
            points={games.weekly.map((w) => ({
              week: w.week_start,
              value: w.per_game,
              detail: `${plural(w.blunders, 'blunder')} in ${plural(w.games, 'game')}`,
            }))}
          />
          <p className="muted">
            {plural(games.blunders, 'blunder')} in {plural(games.games_analysed, 'analysed game')}.
          </p>
          <Breakdowns rows={[games.by_phase, games.by_speed, games.by_color]} />
        </>
      )}

      <h2>Repeat mistakes</h2>
      <p className="muted subtitle">
        Mistakes I'd already trained and made again in a game, by the week of the game.
      </p>
      {repeat_mistakes.length === 0 ? (
        <p className="empty">Repeat mistakes are counted once you start training.</p>
      ) : (
        <TimeChart
          label="Repeat mistakes by week"
          kind="column"
          valueName="Repeat mistakes"
          format={(v) => String(v)}
          points={repeat_mistakes.map((w) => ({
            week: w.week_start,
            value: w.count,
            detail: plural(w.count, 'repeat mistake'),
          }))}
        />
      )}
    </section>
  )
}

function PracticeTiles({ practice: p }: { practice: Stats['practice'] }) {
  const tiles: { label: string; value: string; note?: string }[] = [
    { label: 'Puzzles solved', value: String(p.solved), note: plural(p.attempts, 'attempt') },
    {
      label: 'Accuracy',
      value: p.accuracy === null ? '–' : `${Math.round(p.accuracy * 100)}%`,
      note: 'solved first try',
    },
    { label: 'Streak', value: plural(p.streak_days, 'day') },
    { label: 'Reviews due today', value: String(p.reviews_due) },
    { label: 'Learned', value: String(p.learned), note: 'retired from reviews' },
    { label: 'Puzzles', value: String(p.puzzles_total) },
  ]
  return (
    <ul className="stat-tiles" aria-label="Practice stats">
      {tiles.map((t) => (
        <li key={t.label} className="stat-tile">
          <span className="stat-label">{t.label}</span>
          <span className="stat-value">{t.value}</span>
          {t.note && <span className="stat-note">{t.note}</span>}
        </li>
      ))}
    </ul>
  )
}

const BREAKDOWN_TITLES = ['By game phase', 'By time control', 'By colour']

/** Three horizontal bar lists on one shared scale (same measure: blunders per game). */
function Breakdowns({ rows }: { rows: BlunderRate[][] }) {
  const max = Math.max(0, ...rows.flat().map((r) => r.per_game ?? 0)) || 1
  return (
    <div className="breakdowns">
      {rows.map((rates, k) => (
        <figure key={BREAKDOWN_TITLES[k]} className="bar-list" aria-label={BREAKDOWN_TITLES[k]}>
          <figcaption>{BREAKDOWN_TITLES[k]}</figcaption>
          <ul>
            {rates.map((r) => (
              <li
                key={r.key}
                title={`${plural(r.blunders, 'blunder')} in ${plural(r.games, 'game')}`}
              >
                <span className="bar-label">
                  {LABELS[r.key] ?? r.key}
                  <span className="muted"> · {plural(r.games, 'game')}</span>
                </span>
                <span className="bar-track">
                  <span
                    className="bar"
                    style={{ width: `calc((100% - 2.5rem) * ${(r.per_game ?? 0) / max})` }}
                  />
                  <span className="bar-value">{perGame(r.per_game)}</span>
                </span>
              </li>
            ))}
          </ul>
        </figure>
      ))}
    </div>
  )
}
