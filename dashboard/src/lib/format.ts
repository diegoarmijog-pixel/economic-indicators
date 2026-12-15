import type { IndicatorFormat } from '../types'

/**
 * Number formatting lives in one place so chart axes, tooltips and the data table
 * always agree. Units come from the export payload, never from the raw values.
 */

const compact = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 2,
})

const compactCompact = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
  minimumFractionDigits: 0,
})

const usd = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  maximumFractionDigits: 1,
})

const usdAxis = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  maximumFractionDigits: 0,
})

const decimalOne = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})

const decimalTwo = new Intl.NumberFormat('en-US', {
  maximumFractionDigits: 2,
})

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

export function isMissing(value: number | null | undefined): boolean {
  return value === null || value === undefined || Number.isNaN(value)
}

export interface FormatOptions {
  /** Axis ticks use tighter rounding than tooltips. */
  axis?: boolean
}

export function formatValue(
  value: number | null | undefined,
  format: IndicatorFormat,
  options: FormatOptions = {},
): string {
  if (isMissing(value)) return '—'
  const numeric = value as number
  switch (format) {
    case 'usd_compact':
      return options.axis ? usdAxis.format(numeric) : usd.format(numeric)
    case 'people_compact':
      return options.axis ? compactCompact.format(numeric) : compact.format(numeric)
    case 'decimal_one':
      return options.axis ? decimalTwo.format(numeric) : decimalOne.format(numeric)
    case 'thousands':
      return whole.format(numeric)
    default:
      return String(numeric)
  }
}

export function formatYear(year: number | null | undefined): string {
  return isMissing(year) ? '—' : String(year)
}

const dateFormatter = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
})

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return iso
  return dateFormatter.format(parsed)
}

export function formatPercentChange(
  value: number | null | undefined,
  reference: number | null | undefined,
): string | null {
  if (isMissing(value) || isMissing(reference) || reference === 0) return null
  const change = ((value as number) - (reference as number)) / Math.abs(reference as number)
  return new Intl.NumberFormat('en-US', {
    style: 'percent',
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
    signDisplay: 'exceptZero',
  }).format(change)
}
