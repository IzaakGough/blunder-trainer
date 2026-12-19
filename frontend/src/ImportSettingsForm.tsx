import { useEffect, useState, type FormEvent } from 'react'
import { fetchSettings, saveSettings, type ImportSettings, type Speed } from './api/games'

const SPEEDS: Speed[] = ['bullet', 'blitz', 'rapid', 'classical']

type Status = 'idle' | 'saving' | 'saved' | 'error'

export function ImportSettingsForm() {
  const [settings, setSettings] = useState<ImportSettings | null>(null)
  const [status, setStatus] = useState<Status>('idle')

  useEffect(() => {
    let cancelled = false
    fetchSettings()
      .then((s) => !cancelled && setSettings(s))
      .catch(() => !cancelled && setStatus('error'))
    return () => {
      cancelled = true
    }
  }, [])

  if (!settings) return status === 'error' ? <p className="error">Could not load settings</p> : null

  const update = (patch: Partial<ImportSettings>) => {
    setSettings({ ...settings, ...patch })
    setStatus('idle')
  }

  const toggleSpeed = (speed: Speed, on: boolean) =>
    update({
      speeds: on ? [...settings.speeds, speed] : settings.speeds.filter((s) => s !== speed),
    })

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    if (!settings) return
    setStatus('saving')
    try {
      const lichess_username = settings.lichess_username?.trim() || null
      setSettings(await saveSettings({ ...settings, lichess_username }))
      setStatus('saved')
    } catch {
      setStatus('error')
    }
  }

  return (
    <details className="settings" open={!settings.lichess_username}>
      <summary>Import settings</summary>
      <form onSubmit={onSubmit}>
        <label>
          Lichess username{' '}
          <input
            value={settings.lichess_username ?? ''}
            onChange={(e) => update({ lichess_username: e.target.value })}
          />
        </label>
        <fieldset>
          <legend>Speeds</legend>
          {SPEEDS.map((speed) => (
            <label key={speed}>
              <input
                type="checkbox"
                checked={settings.speeds.includes(speed)}
                onChange={(e) => toggleSpeed(speed, e.target.checked)}
              />{' '}
              {speed}
            </label>
          ))}
        </fieldset>
        <fieldset>
          <legend>Games</legend>
          <label>
            <input
              type="checkbox"
              checked={settings.rated}
              onChange={(e) => update({ rated: e.target.checked })}
            />{' '}
            rated
          </label>
          <label>
            <input
              type="checkbox"
              checked={settings.casual}
              onChange={(e) => update({ casual: e.target.checked })}
            />{' '}
            casual
          </label>
        </fieldset>
        <fieldset>
          <legend>First sync</legend>
          <label>
            last{' '}
            <input
              type="number"
              min={1}
              max={3650}
              value={settings.initial_days}
              onChange={(e) => update({ initial_days: Number(e.target.value) })}
            />{' '}
            days
          </label>{' '}
          <label>
            at most{' '}
            <input
              type="number"
              min={1}
              max={5000}
              value={settings.initial_max_games}
              onChange={(e) => update({ initial_max_games: Number(e.target.value) })}
            />{' '}
            games
          </label>
        </fieldset>
        <button type="submit" disabled={status === 'saving'}>
          Save
        </button>
        {status === 'saved' && <span role="status"> Saved</span>}
        {status === 'error' && <span className="error"> Could not save settings</span>}
      </form>
    </details>
  )
}
