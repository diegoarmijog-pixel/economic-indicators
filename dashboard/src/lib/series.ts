import type { Country } from '../types'

/** One categorical palette, exposed as CSS custom properties so both themes can tune it. */
export const SERIES_COLORS = Array.from({ length: 10 }, (_, index) => `var(--series-${index + 1})`)

export function colorFor(code: string, countries: Country[]): string {
  const index = countries.findIndex((country) => country.code === code)
  return SERIES_COLORS[(index < 0 ? 0 : index) % SERIES_COLORS.length]
}

export function countryName(code: string, countries: Country[]): string {
  return countries.find((country) => country.code === code)?.name ?? code
}
