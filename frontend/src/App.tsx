import { GamesPage } from './GamesPage'
import { HealthStatus } from './HealthStatus'
import { ImportSettingsForm } from './ImportSettingsForm'
import { ReviewPage } from './ReviewPage'

export default function App({ path = window.location.pathname }: { path?: string }) {
  if (path.replace(/\/+$/, '') === '/review') {
    return (
      <main>
        <h1>Blunder Trainer</h1>
        <ReviewPage />
      </main>
    )
  }
  return (
    <main>
      <h1>Blunder Trainer</h1>
      <HealthStatus />
      <ImportSettingsForm />
      <GamesPage />
    </main>
  )
}
