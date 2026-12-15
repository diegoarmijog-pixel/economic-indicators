import { formatValue, isMissing } from '../lib/format'
import { colorFor } from '../lib/series'
import type { Country, IndicatorFormat, SeriesPoint } from '../types'

export interface ChartTooltipProps {
  active?: boolean
  label?: string | number
  rows: SeriesPoint[]
  countries: Country[]
  format: IndicatorFormat
  unitShort: string
  hidden: Set<string>
}

export function ChartTooltip({
  active,
  label,
  rows,
  countries,
  format,
  unitShort,
  hidden,
}: ChartTooltipProps) {
  if (!active || label === undefined) return null
  const year = Number(label)
  const row = rows.find((point) => point.year === year)
  if (!row) return null

  const entries = countries
    .filter((country) => !hidden.has(country.code))
    .map((country) => ({ country, value: row[country.code] }))
    .sort((a, b) => {
      const left = isMissing(a.value) ? -Infinity : (a.value as number)
      const right = isMissing(b.value) ? -Infinity : (b.value as number)
      return right - left
    })

  return (
    <div
      className="pointer-events-none min-w-[236px] rounded-xl border border-line bg-surface/95 p-3 shadow-xl backdrop-blur"
      data-testid="chart-tooltip"
    >
      <div className="mb-2 flex items-baseline justify-between gap-4">
        <p className="text-xs font-semibold text-ink">{year}</p>
        <p className="text-[10px] uppercase tracking-wide text-ink-subtle">{unitShort}</p>
      </div>
      <ul className="space-y-1">
        {entries.map(({ country, value }) => (
          <li key={country.code} className="flex items-baseline gap-2 text-xs">
            <span
              aria-hidden="true"
              className="mt-1 size-2 shrink-0 rounded-full"
              style={{ backgroundColor: colorFor(country.code, countries) }}
            />
            <span className="min-w-0 flex-1 truncate text-ink-muted">{country.name ?? country.code}</span>
            <span className="font-medium tabular-nums text-ink">
              {formatValue(value, format)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}
