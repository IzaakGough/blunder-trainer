import { describe, expect, it } from 'vitest'
import { formatDay, labelIndices, niceTicks, segments } from './scale'

describe('stats chart helpers', () => {
  it('makes clean y ticks covering the max', () => {
    expect(niceTicks(0)).toEqual([0, 1])
    expect(niceTicks(3.2)).toEqual([0, 1, 2, 3, 4])
    expect(niceTicks(1.3)).toEqual([0, 0.5, 1, 1.5])
    expect(niceTicks(7)).toEqual([0, 2, 4, 6, 8])
    expect(niceTicks(2, 4, true)).toEqual([0, 1, 2])
  })

  it('spreads x labels, always including both ends', () => {
    expect(labelIndices(3)).toEqual([0, 1, 2])
    const idx = labelIndices(20)
    expect(idx[0]).toBe(0)
    expect(idx[idx.length - 1]).toBe(19)
    expect(idx.length).toBeLessThanOrEqual(6)
  })

  it('formats ISO dates without timezone drift', () => {
    expect(formatDay('2026-12-07')).toBe('7 Dec')
    expect(formatDay('2026-12-07', true)).toBe('7 Dec 2026')
  })

  it('splits a series into runs at gaps', () => {
    expect(segments([1, null, 2, 3, null])).toEqual([
      [{ i: 0, v: 1 }],
      [
        { i: 2, v: 2 },
        { i: 3, v: 3 },
      ],
    ])
  })
})
