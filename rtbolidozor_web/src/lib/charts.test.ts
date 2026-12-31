import { describe, expect, it } from 'vitest'
import { event, gmnMatch, stats, station } from '../test/data'
import {
  annualChart,
  dailyChart,
  dopplerChart,
  durationChart,
  hourlyChart,
  monthAt,
  multiStationChart,
  stationsChart,
  workingStationsChart,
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

describe('multi-station events and working stations', () => {
  const { daily, weekly } = stats.day_counts!

  it('shows days, or weeks for five years', () => {
    expect(first(multiStationChart(stats, selection)!).data).toEqual(daily.multibolids.total)
    expect(first(workingStationsChart(stats, { ...selection, period: 'month' })!).data).toEqual(daily.stations.slice(-30))
    const chart = workingStationsChart(stats, { ...selection, period: '5year' })!
    expect(first(chart).data).toEqual(weekly.stations)
    expect(categories(chart)).toEqual(weekly.dates)
  })

  it('counts the events of one station', () => {
    const chart = multiStationChart(stats, { ...selection, station: 'AAA-R1' })!
    expect(first(chart)).toMatchObject({ name: 'AAA-R1', data: daily.multibolids.by_station['AAA-R1'] })
  })

  it('is missing until the backend counts them', () => {
    const older = { ...stats, day_counts: undefined }
    expect(multiStationChart(older, selection)).toBeUndefined()
    expect(workingStationsChart(older, selection)).toBeUndefined()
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
  it('shows the index of months and weeks', () => {
    const y = (chart: Chart, i: number) => (chart.series[i] as { data: { y: number }[] }).data.map((point) => point.y)
    expect(y(annualChart(stats), 0)).toEqual(stats.annual_profile.monthly_index)
    expect(y(annualChart(stats), 1)).toEqual(stats.annual_profile.weekly_index)
  })

  it('is empty with statistics from an older backend', () => {
    expect(first(annualChart({ ...stats, annual_profile: {} })).data).toEqual([])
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

it('draws the Doppler shift dashed where the cameras saw nothing', () => {
  const match = gmnMatch([event(1, '2026-12-27T10:15:00Z'), { ...event(2, '2026-12-27T10:15:00Z'), station: station('BBB-R1') }])
  const { series, options } = dopplerChart(match)
  const lines = series as { name: string; color: string; data: { x: number; y: number | null }[] }[]
  expect(lines.map((line) => line.name)).toEqual(['AAA-R1', 'BBB-R1', 'AAA-R1, not seen by cameras', 'BBB-R1, not seen by cameras'])
  expect(options.stroke?.dashArray).toEqual([0, 0, 5, 5])
  expect(lines[2].color).toBe(lines[0].color)
  // Every point is drawn, and the reflection is where the shift is zero
  lines[0].data.forEach((point, i) => expect(point.y ?? lines[2].data[i].y).not.toBeNull())
  expect(lines[0].data.find((point) => Math.abs(point.y ?? 1) === 0)?.x).toBe(0.4)
})
