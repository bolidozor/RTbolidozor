/** Free-form JSON that anyone with the right to change the record can add; {} when empty. */
export type Metadata = Record<string, unknown>

export interface Station {
  identifier: string
  name: string
  location: string
  observatory: string
  status: string
  metadata?: Metadata
}

export interface Observatory {
  identifier: string
  name: string
  location: string
  // Django serializes decimals as strings.
  latitude: string | number
  longitude: string | number
  stations: Station[]
  metadata?: Metadata
}

export interface DataFile {
  id: string
  name: string
  link: string
}

export interface MeteorEvent {
  id: number
  obs_start_time: string
  corrected_start_time: string | null
  time_source: 'gps' | 'gps_interp' | 'ntp' | 'estimate' | 'none' | null
  /** 95 % error of the corrected time in seconds. */
  time_error: number | null
  peak_frequency: number | null
  magnitude: number | null
  duration: number | null
  station: Station
  met_file: DataFile | null
  raw_file: DataFile | null
  metadata?: Metadata
}

export interface MultiStationEvent {
  id: string
  timestamp: string
  status: 'preliminary' | 'precise' | 'cancelled'
  events: MeteorEvent[]
  metadata?: Metadata
  gmn?: GmnMatch[]
  /** Address of the MeteorReport. Only when one event is asked for, null until it is made. */
  report?: string | null
  /** Seconds of the whole recording by event, which is longer than the echo. Only when one event is asked for. */
  recording_lengths?: Record<string, number>
  /** At how many stations the head echo was measured, null until the report is made. Only when asked for. */
  doppler_stations?: number | null
  /** Sent together with doppler_stations. */
  rating?: Rating
}

/** Processing of one multi-station event that staff started by hand. Others get only `allowed: false`. */
export interface ReportTask {
  allowed: boolean
  /** Only events with verified times have a report. */
  possible?: boolean
  state?: 'waiting' | 'running' | 'done' | 'failed' | null
  /** Page of the task with its log. */
  log?: string
  ended?: string
  message?: string | null
  /** Django wants it back in the request that starts the processing. */
  token?: string
}

/** Stars from 0 to 5: the automatic rating, which counts as two votes, together with votes of people. */
export interface Rating {
  stars: number
  automatic: number
  /** The automatic rating is their sum. */
  parts: { stations: number; times: number; cameras: number; head: number }
  votes: number
  votes_average: number | null
}

/** Path of a meteor from the Global Meteor Network. Heights in km, speeds in km/s. */
export interface GmnTrajectory {
  identifier: string
  time: string
  begin_latitude: number
  begin_longitude: number
  begin_height: number
  end_latitude: number
  end_longitude: number
  end_height: number
  initial_speed: number
  length: number
  /** IAU code, empty for a sporadic meteor. */
  shower: string
  magnitude: number | null
  cameras: number
}

export interface GmnRecording {
  event: number
  station: string
  reflection_time: string
  /** Kilometres along the path from the start of the part seen by the cameras. */
  distance: number
  height: number
  head_measured: boolean
  speed_ratio: number | null
  time_shift: number | null
  /** Expected Doppler shift of the head: seconds from the reflection, Hz, seen by the cameras. */
  curve: [seconds: number, hertz: number, optical: boolean][]
  /** Kilometres from GRAVES over the reflection point to the station. */
  signal_path?: number | null
}

export interface GmnMatch {
  trajectory: GmnTrajectory
  /** Identifier of the multi-station event. */
  multibolid?: string | null
  grade: 'confirmed' | 'probable' | 'candidate'
  stations: number
  /** Speed of the head echo divided by the speed from the cameras. */
  speed_ratio: number | null
  time_shift: number | null
  outside_optical: boolean
  optical_lead: number | null
  recordings: GmnRecording[]
}

export interface Snapshot {
  id: number
  snap_file: DataFile | null
  station: string
  timestamp: string
  duration: number | null
}

export interface StationSnapshots {
  station_info: Station
  snapshots: Snapshot[]
}

/** Offsets of both clocks of a station from GPS in one hour, clock minus GPS in seconds. */
export interface TimeStatistics {
  station: string
  hour: string
  sample_offset: number | null
  sample_scatter: number | null
  /** Drift of the sample clock in ppm. */
  drift: number | null
  system_offset: number | null
  system_scatter: number | null
  marks: number
  marks_rejected: number
  marks_on_utc: boolean
  recordings: number
  recordings_gps: number
}

export interface Page<T> {
  count: number
  next: string | null
  previous: string | null
  results: T[]
}

export interface CountsByStation {
  total: number[]
  by_station: Record<string, number[]>
}

interface Histogram {
  labels: string[]
  counts: number[]
}

interface DayCounts {
  dates: string[]
  multibolids: CountsByStation
  stations: number[]
}

export interface Stats {
  generated_at: string
  summary: {
    total_events: number
    total_multibolid: number
    active_stations_5year: number
    active_stations_year: number
    active_stations_month: number
    avg_duration: number | null
    date_to: string | null
  }
  daily: CountsByStation & { dates: string[] }
  weekly_5y: CountsByStation & { weeks: string[] }
  /** The indexes are missing in statistics made by an older backend. */
  annual_profile: {
    monthly_index?: (number | null)[]
    weekly_index?: (number | null)[]
  }
  hourly_year: CountsByStation
  hourly_month: CountsByStation
  duration_hist: Histogram
  frequency_hist: Histogram
  station_totals: { station: string; name: string; count: number }[]
  /** Missing until the backend counts them for the first time. Weeks have the average number of stations per day. */
  day_counts?: { daily: DayCounts; weekly: DayCounts }
}

export async function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, headers: { Accept: 'application/json' } })
  if (!response.ok) throw new Error(`The server answered ${response.status} for ${url}`)
  return response.json() as Promise<T>
}

export interface MatchPage extends Page<GmnMatch> {
  /** The first day from which recordings have been matched, "2026-06-01". */
  matched_since?: string
}

/** The first page of a paged list with the results of all pages. */
export async function getAllPages<T, P extends Page<T>>(url: string, signal?: AbortSignal): Promise<P> {
  const first = await getJson<P>(url, signal)
  if (!first.next) return first
  const pages = Math.ceil(first.count / first.results.length)
  const others = await Promise.all(
    Array.from({ length: pages - 1 }, (_, i) => getJson<P>(`${url}&page=${i + 2}`, signal)),
  )
  return { ...first, next: null, results: [first, ...others].flatMap((page) => page.results) }
}

export const observatoriesUrl = '/api/v1/observatories/'
export const statsUrl = '/api/v1/stats/'

/** All hours of one station, or without a station the latest hour of each. */
export function timeStatisticsUrl(station?: string, from?: Date, to?: Date): string {
  if (!station || !from || !to) return '/api/v1/timeStatistics/'
  return `/api/v1/timeStatistics/?${new URLSearchParams({ station, from: from.toISOString(), to: to.toISOString() })}`
}

export function eventsUrl(from: Date, to: Date): string {
  const params = new URLSearchParams({ from: from.toISOString(), to: to.toISOString(), page_size: '1000' })
  return `/api/v1/events/?${params}`
}

export function multiStationEventsUrl(from: Date, to: Date): string {
  const params = new URLSearchParams({ from: from.toISOString(), to: to.toISOString(), page_size: '500' })
  return `/api/v1/multiStationEvent/?${params}`
}

/** Meteors seen by cameras, from the first day to the last one ("2026-08-12"), both included. */
export function gmnMatchesUrl(from: string, to: string): string {
  const params = new URLSearchParams({ from: `${from}T00:00:00Z`, to: `${to}T23:59:59.999Z`, curves: '0', page_size: '100' })
  return `/api/v1/gmnMatch/?${params}`
}

/** The snapshot endpoint takes the time as YYYYMMDDTHHMMSS. */
export function snapshotsUrl(time: Date): string {
  return `/api/v1/snapshots/${time.toISOString().slice(0, 19).replace(/[:-]/g, '')}/`
}

/** PNG preview of a FITS file, rendered on the server by htfits. */
export function previewUrl(file: DataFile): string {
  return `/f.png?${file.link}`
}

/** The FITS file itself, passed through the backend so that JS9 may load it. */
export function fitsUrl(file: DataFile): string {
  return `/api/v1/fits/?url=${encodeURIComponent(file.link)}`
}
