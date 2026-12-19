import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchTrainingSettings, saveTrainingSettings } from './api/train'
import { TrainingSettingsForm } from './TrainingSettingsForm'

vi.mock('./api/train', () => ({ fetchTrainingSettings: vi.fn(), saveTrainingSettings: vi.fn() }))
const mockFetch = vi.mocked(fetchTrainingSettings)
const mockSave = vi.mocked(saveTrainingSettings)

describe('TrainingSettingsForm', () => {
  beforeEach(() => {
    mockFetch.mockReset().mockResolvedValue({
      new_per_day: 10,
      timezone: 'Europe/London',
      retire_after_days: 120,
    })
    mockSave.mockReset()
  })

  it('saves new-per-day and timezone', async () => {
    mockSave.mockImplementation(async (body) => body)
    render(<TrainingSettingsForm />)
    const perDay = await screen.findByLabelText(/New puzzles per day/)
    expect(perDay).toHaveValue(10)
    await userEvent.clear(perDay)
    await userEvent.type(perDay, '5')
    const tz = screen.getByLabelText(/Timezone/)
    await userEvent.clear(tz)
    await userEvent.type(tz, 'America/New_York ')
    const retire = screen.getByLabelText(/Retire after/)
    expect(retire).toHaveValue(120)
    await userEvent.clear(retire)
    await userEvent.type(retire, '90')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(mockSave).toHaveBeenCalledWith({
      new_per_day: 5,
      timezone: 'America/New_York',
      retire_after_days: 90,
    })
    expect(await screen.findByRole('status')).toHaveTextContent('Saved')
  })

  it('reports a failed save', async () => {
    mockSave.mockRejectedValue(new Error('422'))
    render(<TrainingSettingsForm />)
    await userEvent.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Could not save/)).toBeInTheDocument()
  })
})
