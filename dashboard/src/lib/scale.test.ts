import { describe, expect, it } from 'vitest'
import { niceTicks } from './scale'

describe('niceTicks', () => {
  it('returns round steps for large monetary ranges', () => {
    const scale = niceTicks(1.2e12, 3.1e13, 5)
    expect(scale.domain[0]).toBe(0)
    expect(scale.domain[1] % 1).toBe(0)
    expect(scale.ticks.length).toBeGreaterThanOrEqual(4)
    expect(scale.ticks[1] - scale.ticks[0]).toBe(scale.ticks[2] - scale.ticks[1])
  })

  it('starts per-capita ranges at zero and ends above the maximum', () => {
    const scale = niceTicks(1.7, 20.7, 5)
    expect(scale.domain[0]).toBe(0)
    expect(scale.domain[1]).toBeGreaterThanOrEqual(20.7)
    expect(scale.ticks).toEqual([0, 5, 10, 15, 20, 25])
  })

  it('avoids floating point noise in ticks', () => {
    const scale = niceTicks(0.1, 0.9, 4)
    expect(scale.ticks.every((tick) => String(tick).length <= 5)).toBe(true)
  })

  it('handles a flat series', () => {
    const scale = niceTicks(5, 5, 5)
    expect(scale.domain[0]).toBeLessThan(5)
    expect(scale.domain[1]).toBeGreaterThan(5)
  })
})
