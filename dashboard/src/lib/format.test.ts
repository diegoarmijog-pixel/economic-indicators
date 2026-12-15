import { describe, expect, it } from 'vitest'
import { formatDate, formatPercentChange, formatValue } from './format'

describe('formatValue', () => {
  it('formats USD compactly for axes and tooltips', () => {
    expect(formatValue(30_769_700_000_000, 'usd_compact')).toBe('$30.8T')
    expect(formatValue(30_769_700_000_000, 'usd_compact', { axis: true })).toBe('$31T')
  })

  it('formats population compactly', () => {
    expect(formatValue(1_400_000_000, 'people_compact')).toBe('1.4B')
    expect(formatValue(340_000_000, 'people_compact')).toBe('340M')
  })

  it('formats per-capita decimals and whole numbers', () => {
    expect(formatValue(4.234, 'decimal_one')).toBe('4.2')
    expect(formatValue(8397.2, 'thousands')).toBe('8,397')
  })

  it('renders missing values as an em dash instead of zero', () => {
    expect(formatValue(null, 'decimal_one')).toBe('—')
    expect(formatValue(undefined, 'thousands')).toBe('—')
    expect(formatValue(Number.NaN, 'usd_compact')).toBe('—')
  })

  it('keeps a legitimate zero visible', () => {
    expect(formatValue(0, 'thousands')).toBe('0')
    expect(formatValue(0, 'usd_compact')).toBe('$0')
  })
})

describe('formatDate', () => {
  it('formats ISO timestamps in UTC', () => {
    expect(formatDate('2026-11-11')).toBe('11 Nov 2026')
    expect(formatDate(null)).toBe('—')
  })
})

describe('formatPercentChange', () => {
  it('returns a signed percentage', () => {
    expect(formatPercentChange(110, 100)).toBe('+10.0%')
    expect(formatPercentChange(90, 100)).toBe('-10.0%')
  })

  it('returns null when the reference is missing or zero', () => {
    expect(formatPercentChange(null, 100)).toBeNull()
    expect(formatPercentChange(10, 0)).toBeNull()
  })
})
