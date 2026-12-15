import { formatValue, isMissing } from '../lib/format'
import type { Country, IndicatorFormat, SeriesPoint } from '../types'

interface DataTableProps {
  rows: SeriesPoint[]
  countries: Country[]
  format: IndicatorFormat
  unitShort: string
}

export function DataTable({ rows, countries, format, unitShort }: DataTableProps) {
  return (
    <details className="group mt-1">
      <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 rounded-md px-1 py-1 text-[11px] font-medium text-ink-subtle transition-colors hover:text-ink [&::-webkit-details-marker]:hidden">
        <span className="transition-transform group-open:rotate-90" aria-hidden="true">
          ▸
        </span>
        View data table
        <span className="text-ink-subtle/70">· {unitShort}</span>
      </summary>
      <div className="mt-2 max-h-72 overflow-auto rounded-xl border border-line">
        <table className="w-full border-collapse text-left text-xs">
          <caption className="sr-only">Values by year and country</caption>
          <thead className="sticky top-0 z-10 bg-surface-muted">
            <tr>
              <th
                scope="col"
                className="sticky left-0 z-10 bg-surface-muted px-3 py-2 font-semibold text-ink-muted"
              >
                Year
              </th>
              {countries.map((country) => (
                <th
                  key={country.code}
                  scope="col"
                  title={country.name ?? country.code}
                  className="whitespace-nowrap px-3 py-2 text-right font-semibold text-ink-muted"
                >
                  {country.code}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.year} className="border-t border-line/70 hover:bg-surface-muted/60">
                <th
                  scope="row"
                  className="sticky left-0 bg-surface px-3 py-1.5 font-medium tabular-nums text-ink-muted"
                >
                  {row.year}
                </th>
                {countries.map((country) => {
                  const value = row[country.code]
                  return (
                    <td
                      key={country.code}
                      className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${
                        isMissing(value) ? 'text-ink-subtle/60' : 'text-ink'
                      }`}
                    >
                      {formatValue(value, format)}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}
