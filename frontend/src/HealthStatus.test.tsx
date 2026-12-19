import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchHealth } from './api/health'
import { HealthStatus } from './HealthStatus'

vi.mock('./api/health', () => ({ fetchHealth: vi.fn() }))
const mockFetchHealth = vi.mocked(fetchHealth)

describe('HealthStatus', () => {
  beforeEach(() => {
    mockFetchHealth.mockReset()
  })

  it('shows healthy when the API reports the DB connected', async () => {
    mockFetchHealth.mockResolvedValue({ status: 'ok', database: 'connected' })
    render(<HealthStatus />)
    expect(await screen.findByText('API healthy, DB connected')).toBeInTheDocument()
  })

  it('shows DB unavailable when the API cannot reach the DB', async () => {
    mockFetchHealth.mockResolvedValue({ status: 'ok', database: 'unavailable' })
    render(<HealthStatus />)
    expect(await screen.findByText('API healthy, DB unavailable')).toBeInTheDocument()
  })

  it('shows unreachable when the request fails', async () => {
    mockFetchHealth.mockImplementation(async () => {
      throw new Error('boom')
    })
    render(<HealthStatus />)
    expect(await screen.findByText('API unreachable')).toBeInTheDocument()
  })
})
