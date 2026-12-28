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
  head: { strength: number; noise: number; methods: Partial<Record<Method, Measurement>> } | null
  cameras: {
    reflection: number
    curve: [seconds: number, hertz: number, seen: boolean][]
    /** Hz/s, over the same part of the path as the measurement. */
    slope?: number
    speed?: number
  } | null
  pictures: Extent & { files: Record<Method, string> } | null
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
export const METHOD_COLORS: Record<Method, string> = { spectrogram: '#4f9dff', wavelet: '#f06bd0', iq: '#3fd08a' }
export const CAMERA_COLOR = '#ff9a4d'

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

/** What the chart of all stations has to show: every measured line and its crossing. */
export function commonExtent(stations: ReportStation[]): Extent | null {
  const measured = stations.map(bestMeasurement).filter((m) => m !== undefined)
  if (!measured.length) return null
  const times = measured.flatMap((m) => [m.points[0][0], m.crossing])
  const top = Math.max(...measured.flatMap((m) => m.points.map((p) => p[1])))
  return { begin: Math.min(...times) - 0.03, end: Math.max(...times) + 0.05, low: -300, high: Math.ceil(top / 500) * 500 }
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
