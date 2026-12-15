import { useMemo } from 'react'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { formatValue } from '../lib/format'
import { usePrefersReducedMotion } from '../lib/motion'
import { niceTicks } from '../lib/scale'
import { colorFor } from '../lib/series'
import type { Country, Indicator, SeriesPoint } from '../types'
import { ChartTooltip } from './ChartTooltip'

export type AxisScale = 'linear' | 'log'

interface IndicatorChartProps {
  indicator: Indicator
  rows: SeriesPoint[]
  countries: Country[]
  hidden: Set<string>
  scale: AxisScale
}

export function IndicatorChart({
  indicator,
  rows,
  countries,
  hidden,
  scale,
}: IndicatorChartProps) {
  const prefersReducedMotion = usePrefersReducedMotion()
  const years = rows.map((row) => row.year)
  const firstYear = years[0] ?? indicator.first_year
  const lastYear = years[years.length - 1] ?? indicator.last_year

  const bounds = useMemo(() => {
    let min = Number.POSITIVE_INFINITY
    let max = Number.NEGATIVE_INFINITY
    for (const row of rows) {
      for (const country of countries) {
        if (hidden.has(country.code)) continue
        const value = row[country.code]
        if (typeof value !== 'number' || !Number.isFinite(value)) continue
        if (value < min) min = value
        if (value > max) max = value
      }
    }
    if (!Number.isFinite(min) || !Number.isFinite(max)) return { min: 0, max: 1 }
    return { min, max }
  }, [rows, countries, hidden])

  const useLog = scale === 'log' && bounds.min > 0 && bounds.max > bounds.min
  const linear = useMemo(() => niceTicks(bounds.min, bounds.max, 5), [bounds.min, bounds.max])
  const domain: [number, number] = useLog
    ? [bounds.min * 0.9, bounds.max * 1.05]
    : linear.domain

  const ticks = useMemo(() => {
    const filtered = years.filter((year) => year % 5 === 0)
    if (filtered.length >= 2) return filtered
    return years
  }, [years])

  const ariaLabel = `${indicator.label} for ${countries.length} countries, ${firstYear} to ${lastYear}, ${useLog ? 'logarithmic' : 'linear'} scale. Values are expressed in ${indicator.unit}. Missing observations appear as gaps and are listed in the data table.`

  return (
    <div
      className="relative mt-3 h-[280px] w-full sm:h-[300px]"
      role="img"
      aria-label={ariaLabel}
      data-testid="indicator-chart"
    >
      {hidden.size >= countries.length && (
        <div className="pointer-events-none absolute inset-0 z-10 grid place-items-center">
          <p className="rounded-full border border-line bg-surface/90 px-3 py-1.5 text-xs text-ink-muted shadow-sm">
            All countries hidden — use “Show all” below
          </p>
        </div>
      )}
      <ResponsiveContainer width="100%" height="100%">
        <LineChart
          data={rows}
          margin={{ top: 8, right: 10, bottom: 4, left: 0 }}
          accessibilityLayer
        >
          <CartesianGrid vertical={false} stroke="var(--grid)" strokeDasharray="2 6" />
          <XAxis
            dataKey="year"
            type="number"
            domain={[firstYear, lastYear]}
            ticks={ticks}
            tickFormatter={(value: number) => String(value)}
            tickMargin={10}
            minTickGap={16}
            axisLine={false}
            tickLine={false}
          />
          <YAxis
            width={64}
            scale={useLog ? 'log' : 'linear'}
            domain={domain}
            ticks={useLog ? undefined : linear.ticks}
            tickFormatter={(value: number) => formatValue(value, indicator.format, { axis: true })}
            tickMargin={6}
            axisLine={false}
            tickLine={false}
            allowDataOverflow
          />
          <Tooltip
            cursor={{ stroke: 'var(--border-strong)', strokeDasharray: '3 4' }}
            content={(props) => (
              <ChartTooltip
                active={props.active}
                label={props.label}
                rows={rows}
                countries={countries}
                format={indicator.format}
                unitShort={indicator.unit_short}
                hidden={hidden}
              />
            )}
          />
          {countries.map((country) => (
            <Line
              key={country.code}
              type="monotone"
              dataKey={country.code}
              name={country.name ?? country.code}
              stroke={colorFor(country.code, countries)}
              strokeWidth={2}
              strokeLinecap="round"
              dot={false}
              activeDot={{ r: 4, strokeWidth: 2, stroke: 'var(--surface)' }}
              connectNulls={false}
              hide={hidden.has(country.code)}
              isAnimationActive={!prefersReducedMotion}
              animationDuration={600}
              animationEasing="ease-out"
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}
