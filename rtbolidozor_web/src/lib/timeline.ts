import type { MeteorEvent, MultiStationEvent, Station } from './api'
import { MINUTE, parseUtc, toMinutes } from './time'

export interface TimeWindow {
  start: Date
  end: Date
}

export interface TimelineDot {
  event: MeteorEvent
  pct: number
  size: number
}

export interface TimelineRow {
  station: Station
  dots: TimelineDot[]
}

export function eventTime(event: MeteorEvent): Date {
  return new Date(event.corrected_start_time ?? event.obs_start_time)
}

const TIME_SOURCES = {
  gps: 'GPS',
  gps_interp: 'GPS',
  ntp: 'NTP',
  estimate: 'Estimate',
  none: 'Not corrected',
}

export function hasGpsTime({ time_source: source }: MeteorEvent): boolean {
  return source === 'gps' || source === 'gps_interp'
}

/** Where the time of an event comes from. */
export function timeSource({ time_source }: MeteorEvent): string {
  return TIME_SOURCES[time_source ?? 'none']
}

/** Position of a time inside the window, in percent, kept within 0 and 100. */
export function position(time: Date, { start, end }: TimeWindow): number {
  const pct = ((time.getTime() - start.getTime()) / (end.getTime() - start.getTime())) * 100
  return Math.max(0, Math.min(100, pct))
}

/** Longer meteors get larger dots, from 6 to 28 px. */
export function dotSize(duration: number | null): number {
  return Math.min(28, Math.max(6, 6 + (duration ?? 0) * 8))
}

export function timelineRows(events: MeteorEvent[], window: TimeWindow): TimelineRow[] {
  const rows = new Map<string, TimelineRow>()
  for (const event of events) {
    let row = rows.get(event.station.identifier)
    if (!row) {
      row = { station: event.station, dots: [] }
      rows.set(event.station.identifier, row)
    }
    row.dots.push({ event, pct: position(eventTime(event), window), size: dotSize(event.duration) })
  }
  return [...rows.values()].sort((a, b) => a.station.name.localeCompare(b.station.name))
}

export function axisTicks({ start, end }: TimeWindow) {
  const length = end.getTime() - start.getTime()
  return [0, 25, 50, 75, 100].map((pct) => ({
    pct,
    label: new Date(start.getTime() + (length * pct) / 100).toISOString().replace('T', ' ').slice(5, 16),
  }))
}

export function parseWindow(from: string | null, to: string | null): TimeWindow | null {
  const start = parseUtc(from)
  const end = parseUtc(to)
  return start && end && end > start ? { start, end } : null
}

/** Address of the event browser showing all detections of one multi-station event. */
export function eventsLink(group: MultiStationEvent): string {
  const times = group.events.map((event) => eventTime(event).getTime())
  const params = new URLSearchParams({
    from: toMinutes(new Date(Math.min(...times) - 5 * MINUTE)),
    to: toMinutes(new Date(Math.max(...times) + 5 * MINUTE)),
    selected: group.events.map((event) => event.id).join(','),
  })
  return `/events?${params}`
}
