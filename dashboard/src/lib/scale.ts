export interface NiceScale {
  domain: [number, number]
  ticks: number[]
}

/**
 * Build rounded axis ticks (0 / 5,000 / 10,000 …) instead of Recharts' uneven
 * auto ticks, which produced labels such as 19,250 directly above 15,000.
 */
export function niceTicks(min: number, max: number, count = 5): NiceScale {
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    return { domain: [0, 1], ticks: [0, 1] }
  }
  if (min === max) {
    const step = min === 0 ? 1 : Math.abs(min) / 2
    return { domain: [min - step, min + step], ticks: [min - step, min, min + step] }
  }
  const rawStep = (max - min) / Math.max(1, count)
  const magnitude = 10 ** Math.floor(Math.log10(rawStep))
  const residual = rawStep / magnitude
  const niceResidual = residual <= 1 ? 1 : residual <= 2 ? 2 : residual <= 2.5 ? 2.5 : residual <= 5 ? 5 : 10
  const step = niceResidual * magnitude
  const lower = Math.min(0, Math.floor(min / step) * step)
  const upper = Math.ceil(max / step) * step
  const ticks: number[] = []
  for (let value = lower; value <= upper + step / 2; value += step) {
    // Round to the step's precision to avoid 0.30000000000000004 style labels.
    ticks.push(Number(value.toPrecision(12)))
  }
  return { domain: [ticks[0], ticks[ticks.length - 1]], ticks }
}
