/**
 * Smoke test against the production build.
 *
 * Uses a locally installed Edge/Chrome through playwright-core, so no browser download
 * is required:
 *   npm run preview   # in one terminal
 *   npm run smoke     # in another
 *
 * Override with EDGE_PATH, DASHBOARD_URL or SMOKE_OUT_DIR.
 */
import { existsSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { chromium } from 'playwright-core'

const BROWSER_CANDIDATES = [
  process.env.EDGE_PATH,
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
].filter((candidate) => Boolean(candidate))

const executablePath = BROWSER_CANDIDATES.find((candidate) => existsSync(candidate))
if (!executablePath) {
  throw new Error(
    'No Edge or Chrome installation found. Set EDGE_PATH to the browser executable, ' +
      'for example EDGE_PATH="/usr/bin/chromium" npm run smoke',
  )
}

const URL = process.env.DASHBOARD_URL ?? 'http://127.0.0.1:4173/'
const OUT_DIR = process.env.SMOKE_OUT_DIR ?? os.tmpdir()
const shot = (name) => path.join(OUT_DIR, name)

const failures = []
function check(label, condition) {
  if (condition) {
    console.log(`ok   ${label}`)
  } else {
    failures.push(label)
    console.log(`FAIL ${label}`)
  }
}

const browser = await chromium.launch({ executablePath, headless: true })
const context = await browser.newContext({ viewport: { width: 1500, height: 1100 } })
const page = await context.newPage()

const consoleErrors = []
page.on('console', (message) => {
  if (message.type() === 'error') consoleErrors.push(message.text())
})
page.on('pageerror', (error) => consoleErrors.push(String(error)))

await page.goto(`${URL}?theme=light`, { waitUntil: 'networkidle' })
await page.waitForSelector('article.card')

const cards = page.locator('article.card')
check('renders four indicator charts', (await cards.count()) === 4)

const chartPaths = page.locator('article.card .recharts-line-curve')
check('draws ten series per chart', (await chartPaths.count()) === 40)

const firstCurve = await chartPaths.first().getAttribute('d')
check('series paths contain geometry', Boolean(firstCurve && firstCurve.length > 100))

const legend = page.locator('article.card').first().getByRole('group', { name: 'Toggle countries' })
const chinaChip = legend.getByRole('button', { name: /CHN/ })
check('legend starts pressed', (await chinaChip.getAttribute('aria-pressed')) === 'true')
await chinaChip.click()
check('legend toggles a country off', (await chinaChip.getAttribute('aria-pressed')) === 'false')
check(
  'hidden country persists in storage',
  (await page.evaluate(() => localStorage.getItem('wb-dashboard-hidden-countries')))?.includes('CHN') ??
    false,
)
await legend.getByRole('button', { name: 'Show all' }).click()
check('show all restores every country', (await chinaChip.getAttribute('aria-pressed')) === 'true')

const table = page.locator('article.card').first().locator('details')
await table.locator('summary').click()
const rows = await table.locator('tbody tr').count()
check('data table lists every year', rows === 26)
await table.locator('summary').click()

await page.getByRole('group', { name: 'Y axis scale' }).getByRole('button', { name: 'Log' }).click()
check(
  'log scale is applied to the charts',
  (await cards.first().locator('[role="img"]').getAttribute('aria-label'))?.includes(
    'logarithmic scale',
  ) ?? false,
)
await page.screenshot({ path: shot('wb-smoke-log-light.png'), fullPage: true })
await page.getByRole('group', { name: 'Y axis scale' }).getByRole('button', { name: 'Linear' }).click()

const surface = page.locator('[data-testid="indicator-chart"]').first().locator('svg').first()
const box = await surface.boundingBox()
if (!box) throw new Error('chart surface has no bounding box')
await page.mouse.move(box.x + box.width * 0.62, box.y + box.height * 0.55)
const tooltip = page.locator('[data-testid="chart-tooltip"]').first()
await tooltip.waitFor({ state: 'visible' })
const tooltipText = await tooltip.innerText()
check('tooltip lists country names', tooltipText.includes('United States'))
check('tooltip shows the unit', tooltipText.includes('US$'))
await page.screenshot({ path: shot('wb-smoke-tooltip.png') })

await page.getByRole('button', { name: 'Switch to dark theme' }).click()
check(
  'theme toggle switches to dark',
  (await page.evaluate(() => document.documentElement.dataset.theme)) === 'dark',
)
await page.screenshot({ path: shot('wb-smoke-dark.png'), fullPage: true })

const mobile = await context.newPage()
await mobile.setViewportSize({ width: 390, height: 844 })
await mobile.goto(`${URL}?theme=light`, { waitUntil: 'networkidle' })
await mobile.waitForSelector('article.card')
await mobile.screenshot({ path: shot('wb-smoke-mobile.png'), fullPage: true })
const hasHorizontalScroll = await mobile.evaluate(
  () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
)
check('mobile layout has no horizontal overflow', !hasHorizontalScroll)

check('no console errors', consoleErrors.length === 0)
if (consoleErrors.length > 0) console.log(consoleErrors.join('\n'))

await browser.close()

if (failures.length > 0) {
  console.error(`\n${failures.length} smoke check(s) failed`)
  process.exit(1)
}
console.log('\nAll smoke checks passed')
