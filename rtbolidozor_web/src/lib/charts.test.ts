import { describe, expect, it } from 'vitest'
import { stats } from '../test/data'
import {
  annualChart,
  dailyChart,
  durationChart,
  hourlyChart,
  monthAt,
  stationsChart,
  type Chart,
  type Selection,
} from './charts'

const selection: Selection = { period: 'year', station: 'all', normalized: false }

type Series = { name: string; data: number[] }
const first = (chart: Chart) => chart.series[0] as Series
const categories = (chart: Chart) => chart.options.xaxis!.categories as string[]

describe('daily chart', () => {
  it('shows days of the last year', () => {
    const chart = dailyChart(stats, selection)
    expect(first(chart).data).toEqual(stats.daily.total)
    expect(categories(chart)).toEqual(stats.daily.dates)
  })

  it('shows the last 30 days of one station', () => {
    const chart = dailyChart(stats, { ...selection, period: 'month', station: 'AAA-R1' })
    expect(first(chart).name).toBe('AAA-R1')
    expect(first(chart).data).toEqual(stats.daily.by_station['AAA-R1'].slice(-30))
    expect(categories(chart)).toEqual(stats.daily.dates.slice(-30))
  })

  it('shows weeks for five years, and zeros for a station without events', () => {
    const chart = dailyChart(stats, { ...selection, period: '5year', station: 'BBB-R1' })
    expect(categories(chart)).toEqual(stats.weekly_5y.weeks)
    expect(first(chart).data).toEqual(stats.weekly_5y.total.map(() => 0))
  })
})

describe('hourly chart', () => {
  it('normalizes to the busiest hour', () => {
    const { data } = first(hourlyChart(stats, { ...selection, normalized: true }))
    expect(data[23]).toBe(1)
    expect(data[1]).toBe(0.043)
  })

  it('stays at zero for a station without events', () => {
    const { data } = first(
      hourlyChart(stats, { period: 'month', station: 'BBB-R1', normalized: true }),
    )
    expect(data).toEqual(Array(24).fill(0))
  })
})

describe('annual chart', () => {
  it('uses percent when normalized', () => {
    const y = (chart: Chart) => (chart.series[0] as { data: { y: number }[] }).data.map((point) => point.y)
    expect(y(annualChart(stats, selection))).toEqual(stats.annual_profile.monthly_abs)
    expect(y(annualChart(stats, { ...selection, normalized: true }))).toEqual(stats.annual_profile.monthly_norm)
  })

  it('names months on the axis', () => {
    expect([0, 0.9, 1, 11.5, 12].map(monthAt)).toEqual(['Jan', 'Jan', 'Feb', 'Dec', ''])
  })
})

it('orders stations by the number of events', () => {
  const chart = stationsChart(stats)
  expect(categories(chart)).toEqual(['BBB-R1', 'AAA-R1'])
  expect(first(chart).data).toEqual([9, 5])
})

it('draws durations on a logarithmic axis', () => {
  expect(durationChart(stats).options.yaxis).toMatchObject({ logarithmic: true })
})
