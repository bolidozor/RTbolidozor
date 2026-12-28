import type { TimeStatistics } from './api'
import { HOUR } from './time'

/** "+0.123 s", or "+45 ms" for less than a tenth of a second. */
export function formatOffset(seconds: number | null): string {
  if (seconds === null) return '—'
  const small = Math.abs(seconds) < 0.0995
  const value = small ? (seconds * 1000).toFixed(0) : Math.abs(seconds) < 10 ? seconds.toFixed(3) : seconds.toFixed(1)
  const sign = Number(value) > 0 ? '+' : ''
  return `${sign}${value.replace('-', '−')} ${small ? 'ms' : 's'}`
}

export type OffsetPoint = [time: number, seconds: number | null]

/** One point per hour. Hours without a value are null, so that the line breaks there. */
export function offsetSeries(rows: TimeStatistics[], key: 'sample_offset' | 'system_offset'): OffsetPoint[] {
  const points: OffsetPoint[] = []
  for (const row of rows) {
    const time = Date.parse(row.hour)
    const last = points.at(-1)
    if (last && time - last[0] > HOUR) points.push([last[0] + HOUR, null])
    points.push([time, row[key]])
  }
  return points
}
