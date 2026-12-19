import { useEffect, useState } from 'react'
import { fetchHealth, type Health } from './api/health'

type State = { kind: 'loading' } | { kind: 'loaded'; health: Health } | { kind: 'error' }

export function HealthStatus() {
  const [state, setState] = useState<State>({ kind: 'loading' })

  useEffect(() => {
    let cancelled = false
    fetchHealth()
      .then((health) => !cancelled && setState({ kind: 'loaded', health }))
      .catch(() => !cancelled && setState({ kind: 'error' }))
    return () => {
      cancelled = true
    }
  }, [])

  if (state.kind === 'loading') return <p className="health">Checking API…</p>
  if (state.kind === 'error')
    return (
      <p className="health" data-state="error">
        API unreachable
      </p>
    )

  const dbOk = state.health.database === 'connected'
  return (
    <p className="health" data-state={dbOk ? 'ok' : 'degraded'}>
      {dbOk ? 'API healthy, DB connected' : 'API healthy, DB unavailable'}
    </p>
  )
}
