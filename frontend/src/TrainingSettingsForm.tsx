import { useEffect, useState, type FormEvent } from 'react'
import { fetchTrainingSettings, saveTrainingSettings, type TrainingSettings } from './api/train'

type Status = 'idle' | 'saving' | 'saved' | 'error'

/** Daily-session settings: new puzzles per day and the timezone that decides "today". */
export function TrainingSettingsForm() {
  const [settings, setSettings] = useState<TrainingSettings | null>(null)
  const [status, setStatus] = useState<Status>('idle')

  useEffect(() => {
    let cancelled = false
    fetchTrainingSettings()
      .then((s) => !cancelled && setSettings(s))
      .catch(() => !cancelled && setStatus('error'))
    return () => {
      cancelled = true
    }
  }, [])

  if (!settings) {
    return status === 'error' ? <p className="error">Could not load training settings</p> : null
  }

  const update = (patch: Partial<TrainingSettings>) => {
    setSettings({ ...settings, ...patch })
    setStatus('idle')
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    if (!settings) return
    setStatus('saving')
    try {
      setSettings(await saveTrainingSettings({ ...settings, timezone: settings.timezone.trim() }))
      setStatus('saved')
    } catch {
      setStatus('error')
    }
  }

  return (
    <details className="settings">
      <summary>Training settings</summary>
      <form onSubmit={onSubmit}>
        <label>
          New puzzles per day{' '}
          <input
            type="number"
            min={0}
            max={500}
            value={settings.new_per_day}
            onChange={(e) => update({ new_per_day: Number(e.target.value) })}
          />
        </label>{' '}
        <label>
          Timezone{' '}
          <input
            value={settings.timezone}
            onChange={(e) => update({ timezone: e.target.value })}
            placeholder="Europe/London"
          />
        </label>{' '}
        <button type="submit" disabled={status === 'saving'}>
          Save
        </button>
        {status === 'saved' && <span role="status"> Saved</span>}
        {status === 'error' && <span className="error"> Could not save (unknown timezone?)</span>}
      </form>
    </details>
  )
}
