export type IndicatorFormat = 'usd_compact' | 'people_compact' | 'decimal_one' | 'thousands'

export interface DashboardMeta {
  title: string
  subtitle: string
  country_basis: string
  source_name: string
  source_url: string
  run_id: string | null
  extracted_at: string | null
  source_last_updated: string | null
  generated_at: string
  schema_version: string
  period_start: number
  period_end: number
  observation_count: number
  null_count: number
  warnings: string[]
}

export interface Indicator {
  code: string
  name: string | null
  label: string
  unit: string
  unit_short: string
  format: IndicatorFormat
  description: string
  source_name: string | null
  first_year: number
  last_year: number
}

export interface Country {
  code: string
  name: string | null
  iso2: string | null
  iso3: string | null
  region: string | null
  income_level: string | null
}

/** One row per year; country codes are dynamic keys holding a value or null. */
export type SeriesPoint = { year: number } & Record<string, number | null>

export interface CountryStats {
  points: number
  first_year: number | null
  last_year: number | null
  latest_year: number | null
  latest_value: number | null
}

export interface DashboardData {
  meta: DashboardMeta
  indicators: Indicator[]
  countries: Country[]
  series: Record<string, SeriesPoint[]>
  stats: Record<string, Record<string, CountryStats>>
}
