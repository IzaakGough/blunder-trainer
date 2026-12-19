import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchSettings, saveSettings, type ImportSettings } from './api/games'
import { ImportSettingsForm } from './ImportSettingsForm'

vi.mock('./api/games', () => ({ fetchSettings: vi.fn(), saveSettings: vi.fn() }))
const mockFetch = vi.mocked(fetchSettings)
const mockSave = vi.mocked(saveSettings)

const defaults: ImportSettings = {
  lichess_username: null,
  speeds: ['blitz', 'rapid', 'classical'],
  rated: true,
  casual: true,
  initial_days: 90,
  initial_max_games: 200,
}

describe('ImportSettingsForm', () => {
  beforeEach(() => {
    mockFetch.mockReset()
    mockSave.mockReset()
  })

  it('shows the default filters', async () => {
    mockFetch.mockResolvedValue(defaults)
    render(<ImportSettingsForm />)
    expect(await screen.findByLabelText('blitz')).toBeChecked()
    expect(screen.getByLabelText('bullet')).not.toBeChecked()
    expect(screen.getByLabelText('rated')).toBeChecked()
    expect(screen.getByLabelText('casual')).toBeChecked()
  })

  it('saves the username and filters', async () => {
    mockFetch.mockResolvedValue(defaults)
    mockSave.mockImplementation(async (body) => body)
    render(<ImportSettingsForm />)
    await userEvent.type(await screen.findByLabelText(/Lichess username/), 'someone')
    await userEvent.click(screen.getByLabelText('bullet'))
    await userEvent.click(screen.getByLabelText('casual'))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('Saved')).toBeInTheDocument()
    expect(mockSave).toHaveBeenCalledWith({
      ...defaults,
      lichess_username: 'someone',
      speeds: ['blitz', 'rapid', 'classical', 'bullet'],
      casual: false,
    })
  })
})
