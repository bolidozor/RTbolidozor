import type { ApexOptions } from 'apexcharts'
import type { CountsByStation, GmnMatch, Stats, TimeStatistics } from './api'
import { formatOffset, offsetSeries } from './clocks'
import { extent, heightAt, OTHER_COLOR, stationColors } from './meteor'

export type Period = '5year' | 'year' | 'month'

export interface Selection {
  period: Period
  /** Station identifier, or "all". */
  station: string
  normalized: boolean
}

export interface Chart {
  options: ApexOptions
  series: NonNullable<ApexOptions['series']>
}

// The colors of the signal in the recordings. Both pass the contrast and
// color blindness checks on the background of the cards.
const SERIES = '#f0624f'
const SECOND_SERIES = '#9a6cf0'
const STATIONS = '#fddc9a'

const LABELS = { colors: '#a99fb8', fontSize: '12px' }
const X_AXIS = {
  labels: { style: LABELS },
  axisBorder: { color: '#33284a' },
  axisTicks: { color: '#33284a' },
}
const DARK: ApexOptions = {
  theme: { mode: 'dark' },
  chart: { background: 'transparent', fontFamily: 'inherit', toolbar: { show: false }, animations: { enabled: false } },
  grid: { borderColor: '#33284a', strokeDashArray: 3 },
  yaxis: { labels: { style: LABELS } },
  tooltip: { theme: 'dark' },
  dataLabels: { enabled: false },
  legend: { labels: { colors: '#d8d0e3' } },
}

function barChart(
  id: string,
  name: string,
  categories: string[],
  data: number[],
  color: string,
  columnWidth: string,
): Chart {
  return {
    series: [{ name, data }],
    options: {
      ...DARK,
      chart: { ...DARK.chart, id },
      xaxis: { ...X_AXIS, categories },
      colors: [color],
      plotOptions: { bar: { columnWidth, borderRadius: 2, borderRadiusApplication: 'end' } },
    },
  }
}

/** Bars for the days of the period, or for its weeks when it is five years long. */
function periodChart(id: string, name: string, period: Period, dates: string[], counts: number[], color: string): Chart {
  const last = period === 'month' ? -30 : 0
  const chart = barChart(id, name, dates.slice(last), counts.slice(last), color, '80%')
  chart.options.xaxis!.tickAmount = period === 'month' ? 6 : 12
  return chart
}

const ofStation = (counts: CountsByStation, station: string) =>
  station === 'all' ? counts.total : (counts.by_station[station] ?? counts.total.map(() => 0))

export function dailyChart(stats: Stats, { period, station }: Selection): Chart {
  const weekly = period === '5year'
  const source = weekly ? stats.weekly_5y : stats.daily
  const dates = weekly ? stats.weekly_5y.weeks : stats.daily.dates
  return periodChart('daily', station === 'all' ? 'Events' : station, period, dates, ofStation(source, station), SERIES)
}

const dayCounts = (stats: Stats, period: Period) => stats.day_counts?.[period === '5year' ? 'weekly' : 'daily']

// The counts are small, so without this the axis would repeat rounded numbers.
const SMALL_COUNTS: ApexOptions['yaxis'] = {
  min: 0,
  forceNiceScale: true,
  labels: { style: LABELS, formatter: (value) => String(Number(value.toFixed(1))) },
}

/** Multi-station events, or those that the chosen station recorded. */
export function multiStationChart(stats: Stats, { period, station }: Selection): Chart | undefined {
  const source = dayCounts(stats, period)
  if (!source) return undefined
  const name = station === 'all' ? 'Multi-station events' : station
  const chart = periodChart('multi', name, period, source.dates, ofStation(source.multibolids, station), SECOND_SERIES)
  chart.options.yaxis = SMALL_COUNTS
  return chart
}

export function workingStationsChart(stats: Stats, { period }: Selection): Chart | undefined {
  const source = dayCounts(stats, period)
  if (!source) return undefined
  const chart = periodChart('working', 'Stations', period, source.dates, source.stations, STATIONS)
  chart.options.yaxis = SMALL_COUNTS
  return chart
}

export function hourlyChart(stats: Stats, { period, station, normalized }: Selection): Chart {
  const source = period === 'month' ? stats.hourly_month : stats.hourly_year
  let counts = station === 'all' ? source.total : (source.by_station[station] ?? Array<number>(24).fill(0))
  if (normalized) {
    const max = Math.max(...counts) || 1
    counts = counts.map((count) => Number((count / max).toFixed(3)))
  }
  const hours = Array.from({ length: 24 }, (_, hour) => `${hour}h`)
  const chart = barChart('hourly', 'Count', hours, counts, SERIES, '70%')
  chart.options.xaxis!.labels = {
    ...X_AXIS.labels,
    rotate: 0,
    // Every hour would not fit on a phone.
    formatter: (hour) => (parseInt(String(hour)) % 3 === 0 ? String(hour) : ''),
  }
  chart.options.tooltip = {
    theme: 'dark',
    x: { formatter: (_, options) => `${hours[options?.dataPointIndex ?? 0]} UTC` },
  }
  return chart
}

export function stationsChart(stats: Stats): Chart {
  const top = [...stats.station_totals].sort((a, b) => b.count - a.count).slice(0, 20)
  return barChart('stations', 'Events', top.map((s) => s.station), top.map((s) => s.count), SERIES, '60%')
}

export function durationChart(stats: Stats): Chart {
  const { labels, counts } = stats.duration_hist
  const chart = barChart('duration', 'Count', labels, counts, SERIES, '90%')
  chart.options.yaxis = {
    logarithmic: true,
    logBase: 10,
    min: 1,
    labels: { style: LABELS, formatter: (value) => Math.round(value).toLocaleString('en') },
  }
  return chart
}

export function frequencyChart(stats: Stats): Chart {
  const { labels, counts } = stats.frequency_hist
  return barChart('frequency', 'Count', labels, counts, SERIES, '90%')
}

export function offsetChart(rows: TimeStatistics[], key: 'sample_offset' | 'system_offset', name: string): Chart {
  return {
    series: [{ name, data: offsetSeries(rows, key) }],
    options: {
      ...DARK,
      chart: { ...DARK.chart, id: key, type: 'line', zoom: { enabled: false } },
      stroke: { width: 2, curve: 'straight' },
      markers: { size: rows.length <= 31 ? 3 : 0 },
      colors: [key === 'sample_offset' ? SERIES : SECOND_SERIES],
      xaxis: { ...X_AXIS, type: 'datetime', labels: { ...X_AXIS.labels, datetimeUTC: true } },
      yaxis: { labels: { style: LABELS, formatter: (value) => formatOffset(value) } },
      tooltip: { theme: 'dark', x: { format: 'yyyy-MM-dd HH:mm' } },
    },
  }
}

/**
 * Expected Doppler shift of the head at every station, against the time from the
 * start of the path seen by the cameras. Solid where they saw it, dashed outside.
 */
export function dopplerChart(
  { trajectory, recordings }: GmnMatch,
  colors = stationColors(recordings.map((recording) => recording.station)),
): Chart {
  const start = Date.parse(trajectory.time)
  const shownColors = recordings.map((recording) => colors[recording.station] ?? OTHER_COLOR)
  const lines = [true, false].flatMap((optical) =>
    recordings.map(({ station, reflection_time, curve }, i) => {
      const offset = (Date.parse(reflection_time) - start) / 1000
      return {
        name: optical ? station : `${station}, not seen by cameras`,
        color: shownColors[i],
        // The dashed line starts at the last solid point, so that there is no gap
        data: curve.map(([seconds, hertz, seen], k) => ({
          x: Number((offset + seconds).toFixed(3)),
          y: seen === optical || (!optical && (curve[k - 1]?.[2] === false || curve[k + 1]?.[2] === false)) ? hertz : null,
        })),
      }
    }),
  )
  const used = lines.map((line, i) => ({ ...line, dash: i < recordings.length ? 0 : 5 })).filter(
    (line, i) => i < recordings.length || line.data.some((point) => point.y !== null),
  )
  return {
    series: used.map(({ name, color, data }) => ({ name, color, data })),
    options: {
      ...DARK,
      chart: { ...DARK.chart, type: 'line', zoom: { enabled: false } },
      stroke: { width: 2, curve: 'straight', dashArray: used.map((line) => line.dash) },
      markers: { size: 0 },
      legend: {
        ...DARK.legend,
        showForSingleSeries: true,
        customLegendItems: recordings.map((recording) => recording.station),
        markers: { fillColors: shownColors } as NonNullable<ApexOptions['legend']>['markers'],
        onItemClick: { toggleDataSeries: false },
      },
      xaxis: {
        ...X_AXIS,
        type: 'numeric',
        tickAmount: 5,
        labels: { ...X_AXIS.labels, formatter: (value) => `${Number(value).toFixed(1)} s` },
      },
      yaxis: { labels: { style: LABELS, formatter: (value) => `${Math.round(value)} Hz` } },
      tooltip: { theme: 'dark', shared: false, x: { formatter: (value) => `${Number(value).toFixed(2)} s` } },
    },
  }
}

/** Height of the meteor along its path, and the points that reflected the signal to each station. */
export function sideViewChart({ trajectory: path, recordings }: GmnMatch, colors: Record<string, string>): Chart {
  const point = (km: number) => ({ x: Number(km.toFixed(2)), y: Number(heightAt(path, km).toFixed(2)) })
  const [start, end] = extent(path)
  const [min, max] = [Math.floor(start / 20) * 20, Math.ceil(end / 20) * 20]
  const lines = [
    { name: 'Seen by cameras', color: '#fddc9a', data: [point(0), point(path.length)], width: 4, dash: 0, marker: 0 },
    { name: 'Before', color: '#fddc9a', data: [point(start), point(0)], width: 2, dash: 5, marker: 0 },
    { name: 'After', color: '#fddc9a', data: [point(path.length), point(end)], width: 2, dash: 5, marker: 0 },
    ...recordings.map(({ station, distance, height }) => ({
      name: station,
      color: colors[station] ?? OTHER_COLOR,
      data: [{ x: Number(distance.toFixed(2)), y: Number(height.toFixed(2)) }],
      width: 0,
      dash: 0,
      marker: 7,
    })),
  ]
  return {
    series: lines.map(({ name, color, data }) => ({ name, color, data })),
    options: {
      ...DARK,
      chart: { ...DARK.chart, type: 'line', zoom: { enabled: false } },
      stroke: { width: lines.map((line) => line.width), curve: 'straight', dashArray: lines.map((line) => line.dash) },
      markers: { size: lines.map((line) => line.marker), strokeWidth: 2, strokeColors: '#181122' },
      legend: {
        ...DARK.legend,
        customLegendItems: recordings.map((recording) => recording.station),
        markers: { fillColors: lines.slice(3).map((line) => line.color) } as NonNullable<ApexOptions['legend']>['markers'],
        onItemClick: { toggleDataSeries: false },
      },
      xaxis: {
        ...X_AXIS,
        type: 'numeric',
        min,
        max,
        tickAmount: (max - min) / 20,
        labels: { ...X_AXIS.labels, formatter: (value) => `${Math.round(Number(value))} km` },
      },
      yaxis: { labels: { style: LABELS, formatter: (value) => `${Math.round(value)} km` } },
      tooltip: {
        theme: 'dark',
        shared: false,
        intersect: true,
        x: { formatter: (value) => `${Number(value).toFixed(1)} km` },
        y: { formatter: (value) => `${value.toFixed(1)} km` },
      },
    },
  }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** The month at a place on the annual axis, where 0 is the start of January. */
export function monthAt(position: string | number): string {
  return MONTHS[Math.floor(Number(position))] ?? ''
}

/** Months as bars and weeks as a line, both on an axis counted in months. */
export function annualChart({ annual_profile: profile }: Stats): Chart {
  const format = (value: number | null, digits: number) => (value === null ? 'no data' : `${value.toFixed(digits)}×`)

  return {
    series: [
      {
        name: 'Month',
        type: 'bar',
        data: (profile.monthly_index ?? []).map((y, i) => ({ x: i + 0.5, y })),
      },
      {
        name: 'Week',
        type: 'line',
        data: (profile.weekly_index ?? []).map((y, i) => ({ x: ((i + 0.5) * 7 * 12) / 365, y })),
      },
    ],
    options: {
      ...DARK,
      chart: { ...DARK.chart, id: 'annual', type: 'line' },
      stroke: { width: [0, 2], curve: 'smooth' },
      xaxis: {
        ...X_AXIS,
        type: 'numeric',
        min: 0,
        max: 12,
        tickAmount: 12,
        labels: { ...X_AXIS.labels, formatter: monthAt },
      },
      responsive: [
        {
          breakpoint: 600,
          options: { xaxis: { labels: { formatter: (position: string) => monthAt(position).slice(0, 1) } } },
        },
      ],
      yaxis: { min: 0, labels: { style: LABELS, formatter: (value) => format(value, 1) } },
      colors: [SECOND_SERIES, SERIES],
      plotOptions: { bar: { columnWidth: '100%' } },
      tooltip: {
        theme: 'dark',
        x: { formatter: monthAt },
        y: { formatter: (value) => format(value, 2) },
      },
    },
  }
}
