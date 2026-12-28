import type { ApexOptions } from 'apexcharts'
import type { GmnMatch, Stats, TimeStatistics } from './api'
import { formatOffset, offsetSeries } from './clocks'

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
// One for each station of a meteor, in this order. The set passes the same checks.
const STATIONS = [SERIES, SECOND_SERIES, '#1f9e8a', '#c98500', '#3987e5', '#d55181']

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

export function dailyChart(stats: Stats, { period, station }: Selection): Chart {
  const weekly = period === '5year'
  const source = weekly ? stats.weekly_5y : stats.daily
  const last = period === 'month' ? -30 : 0
  const counts = station === 'all' ? source.total : (source.by_station[station] ?? source.total.map(() => 0))
  const dates = weekly ? stats.weekly_5y.weeks : stats.daily.dates
  const chart = barChart(
    'daily',
    station === 'all' ? 'Events' : station,
    dates.slice(last),
    counts.slice(last),
    SERIES,
    '80%',
  )
  chart.options.xaxis!.tickAmount = period === 'month' ? 6 : 12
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
export function dopplerChart({ trajectory, recordings }: GmnMatch): Chart {
  const start = Date.parse(trajectory.time)
  const shown = recordings.slice(0, STATIONS.length)
  const lines = [true, false].flatMap((optical) =>
    shown.map(({ station, reflection_time, curve }, i) => {
      const offset = (Date.parse(reflection_time) - start) / 1000
      return {
        name: optical ? station : `${station}, not seen by cameras`,
        color: STATIONS[i],
        // The dashed line starts at the last solid point, so that there is no gap
        data: curve.map(([seconds, hertz, seen], k) => ({
          x: Number((offset + seconds).toFixed(3)),
          y: seen === optical || (!optical && (curve[k - 1]?.[2] === false || curve[k + 1]?.[2] === false)) ? hertz : null,
        })),
      }
    }),
  )
  const used = lines.map((line, i) => ({ ...line, dash: i < shown.length ? 0 : 5 })).filter(
    (line, i) => i < shown.length || line.data.some((point) => point.y !== null),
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
        customLegendItems: shown.map((recording) => recording.station),
        markers: { fillColors: STATIONS.slice(0, shown.length) } as NonNullable<ApexOptions['legend']>['markers'],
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

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** The month at a place on the annual axis, where 0 is the start of January. */
export function monthAt(position: string | number): string {
  return MONTHS[Math.floor(Number(position))] ?? ''
}

/** Months as bars and weeks as a line, both on an axis counted in months. */
export function annualChart(stats: Stats, { normalized }: Selection): Chart {
  const profile = stats.annual_profile
  const monthly = normalized ? profile.monthly_norm : profile.monthly_abs
  const weekly = normalized ? profile.weekly_norm : profile.weekly_abs
  const format = (value: number | null, digits: number) => {
    if (value === null) return 'no data'
    return normalized ? `${value.toFixed(digits)}%` : value.toLocaleString('en', { maximumFractionDigits: 1 })
  }

  return {
    series: [
      {
        name: normalized ? 'Monthly %' : 'Monthly avg',
        type: 'bar',
        data: monthly.map((y, i) => ({ x: i + 0.5, y })),
      },
      {
        name: normalized ? 'Weekly %' : 'Weekly avg',
        type: 'line',
        data: weekly.map((y, i) => ({ x: ((i + 0.5) * 7 * 12) / 365, y })),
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
