import { colorFor } from '../lib/series'
import type { Country } from '../types'

interface CountryLegendProps {
  countries: Country[]
  hidden: Set<string>
  onToggle: (code: string) => void
  onShowAll: () => void
}

export function CountryLegend({ countries, hidden, onToggle, onShowAll }: CountryLegendProps) {
  const anyHidden = hidden.size > 0

  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Toggle countries">
      {countries.map((country) => {
        const isHidden = hidden.has(country.code)
        return (
          <button
            key={country.code}
            type="button"
            onClick={() => onToggle(country.code)}
            aria-pressed={!isHidden}
            title={`${country.name ?? country.code} — click to ${isHidden ? 'show' : 'hide'}`}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-1 text-[11px] font-medium transition-all ${
              isHidden
                ? 'border-line bg-transparent text-ink-subtle opacity-60'
                : 'border-line bg-surface-muted text-ink-muted hover:border-line-strong hover:text-ink'
            }`}
          >
            <span
              aria-hidden="true"
              className="size-2 rounded-full transition-opacity"
              style={{
                backgroundColor: colorFor(country.code, countries),
                opacity: isHidden ? 0.35 : 1,
              }}
            />
            <span className={isHidden ? 'line-through' : undefined}>{country.code}</span>
          </button>
        )
      })}
      {anyHidden && (
        <button
          type="button"
          onClick={onShowAll}
          className="ml-1 rounded-full px-2 py-1 text-[11px] font-medium text-accent underline-offset-2 hover:underline"
        >
          Show all
        </button>
      )}
    </div>
  )
}
