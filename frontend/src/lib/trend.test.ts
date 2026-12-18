import type { TrendPoint } from '@/api/types'
import { niceTop } from '@/charts/TrendChart'
import { rateFloor, workingDays } from './trend'

const point = (day: string, total: number, rate: number, exceptions = 0) =>
  ({
    day,
    total_transactions: total,
    match_rate: rate,
    exception_count: exceptions,
  }) as TrendPoint

describe('workingDays', () => {
  it('drops days on which nothing happened', () => {
    const days = workingDays([point('2026-12-11', 400, 0.99), point('2026-12-12', 0, 0)])
    expect(days.map((d) => d.day)).toEqual(['2026-12-11'])
  })
  it('keeps the exceptions of a quiet day but not a rate drawn from a few payments', () => {
    expect(workingDays([point('2026-12-17', 3, 0.33, 18)])).toEqual([
      { day: '2026-12-17', rate: null, exceptions: 18 },
    ])
  })
})

describe('rateFloor', () => {
  const floor = (...rates: number[]) =>
    rateFloor(rates.map((rate) => ({ day: 'd', rate, exceptions: 0 })))
  it('starts the axis at the 5% step below the lowest day', () => {
    expect(floor(0.97, 1)).toBe(0.95)
    expect(floor(0.88, 1)).toBe(0.85)
    expect(floor(0.9, 1)).toBe(0.85) // never on the lowest point itself
  })
  it('stays inside the scale', () => {
    expect(floor(1, 1)).toBe(0.95)
    expect(floor(0)).toBe(0)
    expect(floor()).toBe(0)
  })
})

describe('niceTop', () => {
  it.each([
    [1, 2],
    [3, 4],
    [18, 20],
    [83, 100],
    [100, 100],
    [410, 600],
  ])('covers %i with a round %i', (value, top) => expect(niceTop(value)).toBe(top))
})
