import { GamesPage } from './GamesPage'
import { HealthStatus } from './HealthStatus'
import { ImportSettingsForm } from './ImportSettingsForm'
import { ReviewPage } from './ReviewPage'
import { StatsPage } from './StatsPage'
import { TrainingSettingsForm } from './TrainingSettingsForm'
import { TrainPage } from './TrainPage'

const NAV = [
  { path: '/', label: 'Games' },
  { path: '/train', label: 'Train' },
  { path: '/stats', label: 'Stats' },
] as const

export default function App({ path = window.location.pathname }: { path?: string }) {
  const route = path.replace(/\/+$/, '') || '/'
  return (
    <main>
      <header className="app-header">
        <h1>Blunder Trainer</h1>
        <nav aria-label="Main">
          {NAV.map((item) => (
            <a
              key={item.path}
              href={item.path}
              aria-current={route === item.path ? 'page' : undefined}
            >
              {item.label}
            </a>
          ))}
        </nav>
      </header>
      <Page route={route} />
    </main>
  )
}

function Page({ route }: { route: string }) {
  switch (route) {
    case '/review': // hidden: not in the nav
      return <ReviewPage />
    case '/train':
      return <TrainPage />
    case '/stats':
      return <StatsPage />
    default:
      return (
        <>
          <HealthStatus />
          <ImportSettingsForm />
          <TrainingSettingsForm />
          <GamesPage />
        </>
      )
  }
}
