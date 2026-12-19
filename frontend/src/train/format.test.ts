import { describe, expect, it } from 'vitest'
import { formatTimeControl, relativeDate } from './format'

const now = Date.parse('2026-12-19T12:00:00Z')
const daysAgo = (d: number) => new Date(now - d * 86_400_000).toISOString()

describe('relativeDate', () => {
  it.each([
    [0, 'today'],
    [1, 'yesterday'],
    [3, '3 days ago'],
    [8, 'last week'],
    [20, '2 weeks ago'],
    [45, 'last month'],
    [200, '6 months ago'],
    [800, '2 years ago'],
  ])('%i days ago -> %s', (d, text) => {
    expect(relativeDate(daysAgo(d), now)).toBe(text)
  })
})

describe('formatTimeControl', () => {
  it('shows minutes+increment', () => {
    expect(formatTimeControl('180+2')).toBe('3+2')
    expect(formatTimeControl('90+0')).toBe('1.5+0')
    expect(formatTimeControl('-')).toBe('-')
  })
})
