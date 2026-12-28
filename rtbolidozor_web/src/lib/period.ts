import { HOUR, parseUtc } from './time'

/** Days in UTC, "2026-08-12", both included. */
export interface Period {
  from: string
  to: string
}

/** The longest period that can be shown, so that any calendar month fits. */
export const MAX_DAYS = 31
/** Recordings do not go further back. */
export const FIRST_DAY = '2010-01-01'

const DAY = 24 * HOUR
const day = (time: number) => new Date(time).toISOString().slice(0, 10)
const add = (date: string, days: number) => day(Date.parse(date) + days * DAY)
const earlier = (a: string, b: string) => (a < b ? a : b)
const later = (a: string, b: string) => (a > b ? a : b)

export const today = () => day(Date.now())

export function isDay(value: string | null, last: string): value is string {
  return value !== null && /^\d{4}-\d\d-\d\d$/.test(value) && parseUtc(`${value}T00:00`) !== null && value >= FIRST_DAY && value <= last
}

/** The period from the address; without one, the last month. */
export function readPeriod(from: string | null, to: string | null, last = today()): Period {
  if (isDay(from, last)) return withStart({ from, to: isDay(to, last) ? to : last }, from)
  const end = isDay(to, last) ? to : last
  return { from: add(end, 1 - MAX_DAYS), to: end }
}

/** Moves the start; the end follows when the period would be too long or turned around. */
export function withStart({ to }: Period, from: string): Period {
  return { from, to: to < from ? from : earlier(to, add(from, MAX_DAYS - 1)) }
}

/** Moves the end; the start follows. */
export function withEnd({ from }: Period, to: string): Period {
  return { from: from > to ? to : later(from, add(to, 1 - MAX_DAYS)), to }
}

/** The same number of days right before (-1) or after (1), but not in the future. */
export function shifted({ from, to }: Period, direction: -1 | 1, last = today()): Period {
  const days = Math.round((Date.parse(to) - Date.parse(from)) / DAY)
  const end = earlier(add(to, direction * (days + 1)), last)
  return { from: add(end, -days), to: end }
}
