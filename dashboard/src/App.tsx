import { useCallback, useEffect, useState } from 'react'
import { ChartCard } from './components/ChartCard'
import { Header } from './components/Header'
import type { AxisScale } from './components/IndicatorChart'
import { useDashboardData } from './lib/data'
import { formatDate } from './lib/format'
import { useTheme } from './lib/theme'

const HIDDEN_STORAGE_KEY = 'wb-dashboard-hidden-countries'
const SCALE_STORAGE_KEY = 'wb-dashboard-scale'

function readHiddenCountries(): Set<string> {
  try {
    const raw = localStorage.getItem(HIDDEN_STORAGE_KEY)
    if (!raw) return new Set()
    const parsed: unknown = JSON.parse(raw)
    return Array.isArray(parsed) ? new Set(parsed.filter((item) => typeof item === 'string')) : new Set()
  } catch {
    return new Set()
  }
}

function readScale(): AxisScale {
  try {
    return localStorage.getItem(SCALE_STORAGE_KEY) === 'log' ? 'log' : 'linear'
  } catch {
    return 'linear'
  }
}

export default function App() {
  const { theme, toggleTheme } = useTheme()
  const state = useDashboardData()
  const [hidden, setHidden] = useState<Set<string>>(readHiddenCountries)
  const [scale, setScale] = useState<AxisScale>(readScale)

  useEffect(() => {
    try {
      localStorage.setItem(HIDDEN_STORAGE_KEY, JSON.stringify([...hidden]))
    } catch {
      // Ignore storage failures; the toggle still works for the session.
    }
  }, [hidden])

  useEffect(() => {
    try {
      localStorage.setItem(SCALE_STORAGE_KEY, scale)
    } catch {
      // Ignore storage failures.
    }
  }, [scale])

  const toggleCountry = useCallback((code: string) => {
    setHidden((current) => {
      const next = new Set(current)
      if (next.has(code)) {
        next.delete(code)
      } else {
        next.add(code)
      }
      return next
    })
  }, [])

  const showAll = useCallback(() => setHidden(new Set()), [])

  return (
    <div className="min-h-screen">
      {state.status === 'ready' && (
        <Header
          meta={state.data.meta}
          countryCount={state.data.countries.length}
          indicatorCount={state.data.indicators.length}
          theme={theme}
          scale={scale}
          onToggleTheme={toggleTheme}
          onChangeScale={setScale}
        />
      )}

      <main className="mx-auto max-w-[1440px] px-5 pb-16 pt-8 sm:px-8">
        {state.status === 'loading' && <LoadingState />}

        {state.status === 'error' && (
          <div className="card mx-auto mt-10 max-w-xl p-6">
            <p className="eyebrow text-amber-600 dark:text-amber-400">Data unavailable</p>
            <h2 className="mt-2 text-lg font-semibold">The dashboard payload could not be loaded</h2>
            <p className="mt-2 text-sm leading-relaxed text-ink-muted">{state.message}</p>
          </div>
        )}

        {state.status === 'ready' && (
          <>
            <section className="grid grid-cols-1 gap-5 xl:grid-cols-2">
              {state.data.indicators.map((indicator) => (
                <ChartCard
                  key={indicator.code}
                  indicator={indicator}
                  rows={state.data.series[indicator.code] ?? []}
                  countries={state.data.countries}
                  hidden={hidden}
                  scale={scale}
                  onToggle={toggleCountry}
                  onShowAll={showAll}
                />
              ))}
            </section>

            <section className="mt-8 flex flex-col gap-3 border-t border-line pt-5 text-[11px] leading-relaxed text-ink-subtle sm:flex-row sm:items-start sm:justify-between">
              <p className="max-w-2xl">
                {state.data.meta.country_basis} Missing observations are shown as line gaps and grey
                dashes in the tables; values are never interpolated, zero-filled or converted. Units
                are taken from the indicator definitions because the API returns no unit metadata for
                these series.
              </p>
              <div className="shrink-0 space-y-1 sm:text-right">
                <p>
                  {state.data.meta.observation_count.toLocaleString('en-US')} observations ·{' '}
                  {state.data.meta.null_count} missing values preserved
                </p>
                <p>
                  Run <span className="font-mono">{state.data.meta.run_id ?? 'n/a'}</span> · data
                  extracted {formatDate(state.data.meta.extracted_at)}
                </p>
              </div>
            </section>

            {state.data.meta.warnings.length > 0 && (
              <ul className="mt-4 space-y-1 rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 text-[11px] text-amber-700 dark:text-amber-300">
                {state.data.meta.warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            )}
          </>
        )}
      </main>
    </div>
  )
}

function LoadingState() {
  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-2" aria-busy="true" aria-live="polite">
      {[0, 1, 2, 3].map((index) => (
        <div key={index} className="card animate-pulse p-6">
          <div className="h-3 w-24 rounded bg-line" />
          <div className="mt-3 h-5 w-2/3 rounded bg-line" />
          <div className="mt-4 h-3 w-full rounded bg-line/70" />
          <div className="mt-6 h-56 rounded-xl bg-surface-muted" />
        </div>
      ))}
      <span className="sr-only">Loading indicator data…</span>
    </div>
  )
}
