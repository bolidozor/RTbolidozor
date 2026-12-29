import type { Extent } from './report'
import type { Decibels } from './viridis'

/** Sudden changes in the recordings of one report, see signal_marks.py. Times are on the time scale of the report. */
export interface ReportMarks {
  /** GRAVES switches its beam at `first` and then every `period` seconds. */
  first: number
  period: number
  stations: StationMarks[]
}

export interface StationMarks {
  station: string
  name: string
  event: number
  /** Without time from GPS the delays contain the error of the clock. */
  gps: boolean
  /** How long the signal would fly straight from GRAVES, in ms. */
  direct: number
  switches: Switch[]
  /** How late the clock without GPS was, in ms, computed from the switches. */
  late: number | null
  /** When the receiver lost a sample. */
  lost: number[]
  /** GPS marks, every ten seconds. */
  marks: number[]
  /** Short pulses over the whole band. */
  pulses: number[]
  /** The whole searched part of the recording. */
  picture: (Extent & { file: string; decibels: Decibels }) | null
}

export interface Switch {
  grid: number
  /** How long after the grid it arrived, in ms, with its error. */
  delay: number
  error: number
  trusted: boolean
}

/** The same as in Marks.css; the camera path is already orange. */
export const SWITCH_COLOR = '#ff6a3d'

/** Lines of all switches between two times: where they were measured, otherwise where they should be. */
export function switchLines(
  { first, period }: ReportMarks,
  station: StationMarks,
  begin: number,
  end: number,
): { time: number; measured?: Switch }[] {
  const lines = []
  for (let i = Math.floor((begin - first) / period); first + i * period <= end; i++) {
    const grid = first + i * period
    const measured = station.switches.find((other) => Math.abs(other.grid - grid) < period / 2)
    const time = grid + (measured ? measured.delay / 1000 : 0)
    if (time >= begin && time <= end) lines.push({ time, measured })
  }
  return lines
}

export interface Shift {
  station: StationMarks
  /** Difference from the reference station in ms, null without a common switch. */
  shift: number | null
  error: number
}

/**
 * How the switches at each station are shifted against the station that measured the most of them. Only differences
 * of the same switch count, because the reflection point can move between two of them.
 */
export function shifts({ stations }: ReportMarks): { reference: StationMarks | null; shifts: Shift[] } {
  const trusted = (station: StationMarks) => station.switches.filter((other) => other.trusted)
  const mean = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / values.length
  const exact = stations.filter((station) => station.gps && trusted(station).length)
  if (!exact.length) return { reference: null, shifts: [] }
  const reference = exact.reduce((best, station) => {
    const more = trusted(station).length - trusted(best).length
    return more > 0 || (more === 0 && mean(trusted(station).map((s) => s.delay)) < mean(trusted(best).map((s) => s.delay))) ? station : best
  })
  return {
    reference,
    shifts: exact.map((station) => {
      const pairs = trusted(station).flatMap((mine) => {
        const other = trusted(reference).find(({ grid }) => Math.abs(grid - mine.grid) < 0.01)
        return other ? [[mine, other]] : []
      })
      if (!pairs.length) return { station, shift: null, error: 0 }
      return {
        station,
        shift: mean(pairs.map(([mine, other]) => mine.delay - other.delay)),
        // Errors of the clocks do not get smaller with more switches
        error: station === reference ? 0 : mean(pairs.map(([mine, other]) => Math.hypot(mine.error, other.error))),
      }
    }),
  }
}

/** Kilometres that light flies in a millisecond. */
export const KM_PER_MS = 299.792458

// GRAVES switches this much after the grid, in ms, found by comparing 21 delays with paths seen by cameras
export const LAG = 0.046
const LAG_ERROR = 0.004

/** How far the signal flew from GRAVES over the meteor to the station. Null where the clock is not exact enough. */
export function pathLength({ gps }: StationMarks, { delay, error }: Switch): { km: number; error: number } | null {
  return gps ? { km: (delay - LAG) * KM_PER_MS, error: Math.hypot(error, LAG_ERROR) * KM_PER_MS } : null
}

export function formatLength(station: StationMarks, one: Switch): string | null {
  const length = pathLength(station, one)
  if (!length) return null
  // An uncertain switch can be off by more than its error
  return one.trusted ? `${length.km.toFixed(0)} ± ${Math.ceil(length.error)} km` : `${length.km.toFixed(0)} km ?`
}
