import { useMemo } from 'react'
import { formatValue, isMissing } from '../lib/format'
import type { Country, Indicator, SeriesPoint } from '../types'
import { CountryLegend } from './CountryLegend'
import { DataTable } from './DataTable'
import type { AxisScale } from './IndicatorChart'
import { IndicatorChart } from './IndicatorChart'

interface ChartCardProps {
  indicator: Indicator
  rows: SeriesPoint[]
  countries: Country[]
  hidden: Set<string>
  scale: AxisScale
  onToggle: (code: string) => void
  onShowAll: () => void
}

export function ChartCard({
  indicator,
  rows,
  countries,
  hidden,
  scale,
  onToggle,
  onShowAll,
}: ChartCardProps) {
  const insight = useMemo(() => {
    const last = rows[rows.length - 1]
    if (!last) return null
    const ranked = countries
      .filter((country) => !hidden.has(country.code))
      .map((country) => ({ country, value: last[country.code] }))
      .filter((entry) => !isMissing(entry.value))
      .sort((a, b) => (b.value as number) - (a.value as number))
    if (ranked.length === 0) return null
    const leader = ranked[0]
    const runnerUp = ranked[1]
    return {
      year: last.year,
      leader: leader.country.name ?? leader.country.code,
      leaderValue: formatValue(leader.value, indicator.format),
      runnerUp: runnerUp
        ? `${runnerUp.country.name ?? runnerUp.country.code} ${formatValue(runnerUp.value, indicator.format)}`
        : null,
      hiddenCount: hidden.size,
    }
  }, [rows, countries, hidden, indicator.format])

  return (
    <article className="card flex flex-col p-5 sm:p-6">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow" title={indicator.code}>
            {indicator.label}
          </p>
          <h2 className="mt-1 text-[15px] font-semibold leading-snug tracking-tight sm:min-h-[2.75rem] sm:text-base">
            {indicator.name ?? indicator.label}
          </h2>
        </div>
        <span className="chip shrink-0 whitespace-nowrap">{indicator.unit}</span>
      </div>

      <p className="mt-2 text-xs leading-relaxed text-ink-muted sm:min-h-[2rem]">
        {indicator.description}
      </p>

      <IndicatorChart
        indicator={indicator}
        rows={rows}
        countries={countries}
        hidden={hidden}
        scale={scale}
      />

      <div className="mt-2">
        <CountryLegend
          countries={countries}
          hidden={hidden}
          onToggle={onToggle}
          onShowAll={onShowAll}
        />
      </div>

      {insight && (
        <p className="mt-3 border-t border-line pt-3 text-[11px] leading-relaxed text-ink-subtle">
          <span className="font-medium text-ink-muted">{insight.year}</span>
          {' · '}
          {insight.leader} leads at{' '}
          <span className="font-medium text-ink-muted">{insight.leaderValue}</span>
          {insight.runnerUp && <span> · next: {insight.runnerUp}</span>}
          {insight.hiddenCount > 0 && (
            <span> · {insight.hiddenCount} hidden</span>
          )}
        </p>
      )}

      <DataTable
        rows={rows}
        countries={countries}
        format={indicator.format}
        unitShort={indicator.unit_short}
      />
    </article>
  )
}
