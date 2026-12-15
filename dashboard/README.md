# Indicators dashboard

Static, single-page view of the published World Bank indicator export: one line chart
per indicator, year on the X axis, value and unit on the Y axis, and the ten countries
as the legend.

Stack: Vite 8, React 19, TypeScript, Tailwind CSS v4, Recharts 3. No backend.

## Data

`public/data/dashboard.json` is generated from the pipeline's Parquet tables:

```bash
cd ..
python main.py run --config config/extraction_config.yaml   # refresh observations
python main.py export-dashboard                              # rewrite the payload
```

The payload keeps missing observations as `null`; the charts show gaps instead of
interpolating or zero-filling.

## Commands

Node 24 is installed on Windows. From WSL, route npm through `cmd.exe`; from
PowerShell, call npm directly.

```bash
npm install
cmd.exe /c "npm run dev"      # http://127.0.0.1:5173
cmd.exe /c "npm run build"    # static bundle in dist/
cmd.exe /c "npm run preview"  # serve dist/ on http://127.0.0.1:4173
```

`npm run build` runs `tsc --noEmit` first.

## Checks

```bash
npm run typecheck   # strict TypeScript
npm test            # Vitest: formatting, null handling, axis ticks
npm run smoke       # Playwright against the preview server (uses installed Edge)
```

`npm run smoke` expects `npm run preview` to be running on port 4173. Override with
`DASHBOARD_URL`, `EDGE_PATH` or `SMOKE_OUT_DIR` if needed; it writes screenshots to
`%TEMP%` by default.

## Layout

```text
src/
├── App.tsx                  layout, persisted legend/scale state
├── components/
│   ├── Header.tsx           provenance, theme toggle, linear/log switch
│   ├── ChartCard.tsx        card shell, insight line, data table
│   ├── IndicatorChart.tsx   Recharts line chart and axis ticks
│   ├── ChartTooltip.tsx     ranked country values at the hovered year
│   ├── CountryLegend.tsx    toggleable country chips
│   └── DataTable.tsx        accessible fallback table
├── lib/
│   ├── data.ts              fetch payload
│   ├── format.ts            Intl compact/currency/percent formatting
│   ├── scale.ts             rounded axis ticks
│   ├── theme.ts             system default, persisted override
│   ├── motion.ts            prefers-reduced-motion
│   └── series.ts            country colour mapping
└── types.ts                 payload contract
```

Units for the Y axis come from the export (`unit` / `unit_short`) because the World
Bank API returns an empty unit for these indicators.
