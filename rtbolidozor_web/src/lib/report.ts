import type { GmnMatch } from './api'
import type { Decibels } from './viridis'

/** The package of measurements that the backend makes for every multi-station event, see reports.py. */
export interface MeteorReport {
  id: string
  made_at: string
  /** All times in the report are seconds from this whole second, UTC. */
  zero: string
  cameras: {
    identifier: string
    /** Speed in km/s. */
    speed: number
    /** Radio time minus camera time in seconds, null when no head was measured. The curves are shifted by it. */
    time_shift: number | null
  } | null
  stations: ReportStation[]
}

export interface ReportStation {
  station: string
  name: string
  event: number
  time_source: string | null
  time_error: number | null
  /** The part of the recording with the echo. `whole` is false when it goes on after the searched part. Older reports lack it. */
  echo?: { begin: number; end: number; whole: boolean } | null
  head: { strength: number; noise: number; methods: Partial<Record<Method, Measurement>> } | null
  cameras: {
    reflection: number
    curve: [seconds: number, hertz: number, seen: boolean][]
    /** Hz/s, over the same part of the path as the measurement. */
    slope?: number
    speed?: number
  } | null
  /** Gray pictures; black and white are the `decibels` over the noise. Reports before version 3 lack them. */
  pictures: Extent & { files: Record<Method, string>; decibels?: Decibels } | null
}

export interface Measurement {
  /** How fast the shift falls, in Hz/s, with its statistical error. */
  slope: number
  error: number
  /** When the shift passes zero, which is the moment of the reflection. */
  crossing: number
  points: [seconds: number, hertz: number][]
}

export interface Extent {
  begin: number
  end: number
  low: number
  high: number
}

export const METHODS = ['spectrogram', 'wavelet', 'iq'] as const
export type Method = (typeof METHODS)[number]
export const METHOD_NAMES: Record<Method, string> = { spectrogram: 'Spectrogram', wavelet: 'Wavelet', iq: 'I/Q' }
// Readable on every color of the pictures
export const METHOD_COLORS: Record<Method, string> = { spectrogram: '#ffffff', wavelet: '#7fe0ff', iq: '#ff5fe0' }
export const CAMERA_COLOR = '#ffb000'

/** The most precise method that measured the head at this station. */
export function bestMeasurement({ head }: ReportStation): Measurement | undefined {
  return head ? (head.methods.iq ?? head.methods.spectrogram ?? head.methods.wavelet) : undefined
}

/** Can the time of this station be compared with the others to milliseconds? */
export function hasPreciseTime({ time_source: source }: ReportStation): boolean {
  return source === 'gps' || source === 'gps_interp'
}

/** The fitted line, from the first to the last measured point. */
export function fittedLine({ slope, crossing, points }: Measurement): [number, number][] {
  return [points[0][0], points[points.length - 1][0]].map((t) => [t, slope * (crossing - t)])
}

/** The camera curve in pieces, so that the part the cameras did not see can be dashed. */
export function cameraPieces(curve: [number, number, boolean][]): { seen: boolean; points: [number, number][] }[] {
  const pieces: { seen: boolean; points: [number, number][] }[] = []
  for (const [t, f, seen] of curve) {
    const last = pieces[pieces.length - 1]
    if (last && last.seen === seen) last.points.push([t, f])
    else pieces.push({ seen, points: last ? [last.points[last.points.length - 1], [t, f]] : [[t, f]] })
  }
  return pieces
}

/** One station in the chart of all of them. Times are in seconds from a common whole second. */
export interface HeadLine {
  event: number
  station: string
  name: string
  measurement?: Measurement
  /** Can its time be compared with the others to milliseconds? */
  precise: boolean
  /** Expected from the camera path, empty without one. */
  curve: [seconds: number, hertz: number, seen: boolean][]
}

/**
 * Joins the measurements with the expected curves on the time scale of the report. Its curves are already
 * shifted to the radio time; curves that it does not have come from the match and get the same shift.
 */
export function headLines(
  report: MeteorReport | null,
  match: GmnMatch | undefined,
  names: Record<string, string>,
): { zero: string; lines: HeadLine[] } {
  const start = report?.zero ?? match?.trajectory.time ?? new Date(0).toISOString()
  const zero = Math.floor(Date.parse(start) / 1000) * 1000
  const same = report?.cameras && report.cameras.identifier === match?.trajectory.identifier
  const shift = (same && report.cameras?.time_shift) || 0
  const expected = new Map(
    (match?.recordings ?? []).map(({ event, station, reflection_time, curve }) => {
      const reflection = (Date.parse(reflection_time) - zero) / 1000 + shift
      const line: HeadLine = {
        event,
        station,
        name: names[station] ?? station,
        precise: false,
        curve: curve.map(([t, f, seen]) => [reflection + t, f, seen]),
      }
      return [event, line]
    }),
  )
  const lines = (report?.stations ?? []).map((station): HeadLine => {
    const curve = station.cameras?.curve ?? expected.get(station.event)?.curve ?? []
    expected.delete(station.event)
    return {
      event: station.event,
      station: station.station,
      name: station.name,
      measurement: bestMeasurement(station),
      precise: hasPreciseTime(station),
      curve,
    }
  })
  return {
    zero: new Date(zero).toISOString(),
    lines: [...lines, ...expected.values()].filter((line) => line.measurement || line.curve.length),
  }
}

/** Where the curve passes zero, or null when it does not. */
function curveCrossing(curve: HeadLine['curve']): number | null {
  for (let i = 1; i < curve.length; i++) {
    const [[t0, f0], [t1, f1]] = [curve[i - 1], curve[i]]
    if (f0 >= 0 && f1 <= 0 && f0 !== f1) return t0 + ((t1 - t0) * f0) / (f0 - f1)
  }
  return null
}

/**
 * What the chart of all stations has to show: every measured line and every crossing. The curves run
 * a second to both sides, so next to measurements only their part around them is shown.
 */
export function commonExtent(lines: HeadLine[]): Extent | null {
  if (!lines.length) return null
  const measured = lines.map((line) => line.measurement).filter((m) => m !== undefined)
  const curves = lines.flatMap((line) => line.curve)
  const up = (hertz: number) => Math.ceil(hertz / 500) * 500
  if (!measured.length) {
    const [times, shifts] = [curves.map(([t]) => t), curves.map(([, f]) => f)]
    return { begin: Math.min(...times), end: Math.max(...times), low: -up(-Math.min(...shifts)), high: up(Math.max(...shifts)) }
  }
  const times = measured.flatMap((m) => [m.points[0][0], m.crossing])
  const top = Math.max(...measured.flatMap((m) => m.points.map((p) => p[1])))
  if (!curves.length) return { begin: Math.min(...times) - 0.03, end: Math.max(...times) + 0.05, low: -300, high: up(top) }
  times.push(...lines.map((line) => curveCrossing(line.curve)).filter((t) => t !== null))
  return { begin: Math.min(...times) - 0.05, end: Math.max(...times) + 0.12, low: -1000, high: up(top) + 500 }
}

/** Round numbers between two limits, about `count` of them. */
export function ticks(low: number, high: number, count: number): number[] {
  const rough = (high - low) / count
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map((n) => n * power).find((n) => n >= rough) ?? 10 * power
  const result = []
  for (let i = Math.ceil(low / step - 1e-9); i * step <= high + step * 1e-9; i++) result.push(Number((i * step).toPrecision(12)))
  return result
}

export function formatSlope({ slope, error }: Measurement): string {
  return `${(slope / 1000).toFixed(2)} ± ${Math.max(error / 1000, 0.01).toFixed(2)}`
}

/** Address of another file of the same report, with the same version. */
export function reportFile(url: string, name: string): string {
  const [address, query] = url.split('?')
  return address.slice(0, address.lastIndexOf('/') + 1) + name + (query ? `?${query}` : '')
}
