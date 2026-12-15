import { formatDate } from '../lib/format'
import type { DashboardMeta } from '../types'
import type { AxisScale } from './IndicatorChart'

interface HeaderProps {
  meta: DashboardMeta
  countryCount: number
  indicatorCount: number
  theme: 'light' | 'dark'
  scale: AxisScale
  onToggleTheme: () => void
  onChangeScale: (scale: AxisScale) => void
}

export function Header({
  meta,
  countryCount,
  indicatorCount,
  theme,
  scale,
  onToggleTheme,
  onChangeScale,
}: HeaderProps) {
  const updated = meta.source_last_updated ?? meta.extracted_at

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-bg/80 backdrop-blur-xl">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-4 px-5 py-4 sm:px-8 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="chip border-accent/25 bg-accent-soft text-accent">
              World Bank · {meta.source_name}
            </span>
            <span className="chip">
              {meta.period_start}–{meta.period_end}
            </span>
            <span className="chip">{countryCount} economies</span>
            <span className="chip">{indicatorCount} indicators</span>
          </div>
          <h1 className="mt-2 text-xl font-semibold tracking-tight sm:text-2xl">
            {meta.title}
          </h1>
          <p className="mt-1 max-w-3xl text-xs leading-relaxed text-ink-muted sm:text-sm">
            {meta.subtitle} · GDP, population, CO₂ emissions and electricity use per capita,{' '}
            {meta.period_start}–{meta.period_end}.
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <div className="hidden text-right text-[11px] leading-tight text-ink-subtle sm:block">
            <p>Data updated {formatDate(updated)}</p>
            <p className="font-mono">
              {meta.observation_count.toLocaleString('en-US')} observations
            </p>
          </div>
          <div
            className="flex items-center rounded-lg border border-line bg-surface p-0.5 text-[11px] font-medium"
            role="group"
            aria-label="Y axis scale"
          >
            {(['linear', 'log'] as const).map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => onChangeScale(option)}
                aria-pressed={scale === option}
                className={`rounded-md px-2.5 py-1 capitalize transition-colors ${
                  scale === option
                    ? 'bg-accent-soft text-accent'
                    : 'text-ink-subtle hover:text-ink'
                }`}
              >
                {option}
              </button>
            ))}
          </div>
          <a
            className="rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-muted transition-colors hover:border-line-strong hover:text-ink"
            href={meta.source_url}
            target="_blank"
            rel="noreferrer"
          >
            World Bank data ↗
          </a>
          <button
            type="button"
            onClick={onToggleTheme}
            aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
            aria-pressed={theme === 'dark'}
            className="grid size-9 place-items-center rounded-lg border border-line bg-surface text-ink-muted transition-colors hover:border-line-strong hover:text-ink"
          >
            {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
          </button>
        </div>
      </div>
    </header>
  )
}

function SunIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4" strokeLinecap="round" />
    </svg>
  )
}

function MoonIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d="M21 13.2A8.5 8.5 0 1 1 10.8 3a6.6 6.6 0 0 0 10.2 10.2Z" strokeLinejoin="round" />
    </svg>
  )
}
