import type { TrendPoint } from '@/api/types'

/** Below this a day's match rate says nothing: one late payment would move it by ten points. */
const ENOUGH_PAYMENTS = 10
const STEP = 0.05

export interface WorkingDay {
  day: string
  rate: number | null
  exceptions: number
}

/** Banks do not settle on weekends and holidays, so those days are dropped, not drawn as gaps. */
export function workingDays(points: TrendPoint[]): WorkingDay[] {
  return points
    .filter((p) => p.total_transactions >= ENOUGH_PAYMENTS || p.exception_count > 0)
    .map((p) => ({
      day: p.day,
      rate: p.total_transactions >= ENOUGH_PAYMENTS ? p.match_rate : null,
      exceptions: p.exception_count,
    }))
}

/** Where a rate axis starts: the 5% step below the lowest day, so small movements are visible. */
export function rateFloor(days: WorkingDay[]): number {
  const rates = days.flatMap((d) => (d.rate === null ? [] : [d.rate]))
  if (rates.length === 0) return 0
  const below = Math.floor((Math.min(...rates) - 0.001) / STEP) * STEP
  return Math.max(0, Math.min(0.95, Math.round(below * 100) / 100))
}
