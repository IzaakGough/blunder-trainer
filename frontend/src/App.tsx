import { GamesPage } from './GamesPage'
import { HealthStatus } from './HealthStatus'
import { ImportSettingsForm } from './ImportSettingsForm'

export default function App() {
  return (
    <main>
      <h1>Blunder Trainer</h1>
      <HealthStatus />
      <ImportSettingsForm />
      <GamesPage />
    </main>
  )
}
