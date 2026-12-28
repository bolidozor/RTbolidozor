import type { GmnMatch, GmnTrajectory, MeteorEvent, MultiStationEvent, Observatory } from './api'
import { bestMeasurement, type MeteorReport } from './report'
import { eventTime } from './timeline'

export type Place = [latitude: number, longitude: number]

/** The transmitter whose reflections the stations hear, in Broye-les-Pesmes. */
export const GRAVES: Place = [47.348, 5.5151]

// How far outside the part seen by cameras the backend looks for reflections, see gmn_geometry.py
const BEFORE_KM = 30
const AFTER_KM = 20
const HEIGHTS_KM = [60, 140]

/** One color for each station of a meteor. They pass the contrast and color blindness checks on the cards. */
const COLORS = ['#f0624f', '#9a6cf0', '#1f9e8a', '#c98500', '#3987e5', '#d55181']
export const OTHER_COLOR = '#a99fb8'
/** Paths seen by cameras. */
export const PATH_COLOR = '#fddc9a'

/** Colors by station identifier, the same in the map, the charts and the list of recordings. */
export function stationColors(stations: string[]): Record<string, string> {
  const unique = [...new Set(stations)].sort()
  return Object.fromEntries(unique.map((station, i) => [station, COLORS[i] ?? OTHER_COLOR]))
}

/** How well a meteor was observed. Null means unknown: no match with cameras, or no report yet. */
export function groupCounts({ events, gmn, doppler_stations }: MultiStationEvent) {
  return {
    stations: new Set(events.map((event) => event.station.identifier)).size,
    cameras: gmn?.length ? Math.max(...gmn.map((match) => match.trajectory.cameras)) : null,
    measured: doppler_stations ?? null,
  }
}

/** The page of one multi-station event. */
export function multibolidLink(id: string): string {
  return `/multibolid/${encodeURIComponent(id)}`
}

/** Height in km at a distance along the path. The path is short, so the curve of the Earth does not matter. */
export function heightAt(path: GmnTrajectory, km: number): number {
  return path.begin_height + ((path.end_height - path.begin_height) * km) / path.length
}

export function placeAt(path: GmnTrajectory, km: number): Place {
  const part = km / path.length
  return [
    path.begin_latitude + (path.end_latitude - path.begin_latitude) * part,
    path.begin_longitude + (path.end_longitude - path.begin_longitude) * part,
  ]
}

/** Both ends of the path with the parts that the cameras did not see, in km from the start of the seen part. */
export function extent(path: GmnTrajectory): [start: number, end: number] {
  const slope = (path.end_height - path.begin_height) / path.length
  // Distances where the path crosses the height limits; a level path never does
  const limits = slope ? HEIGHTS_KM.map((height) => (height - path.begin_height) / slope).sort((a, b) => a - b) : [-Infinity, Infinity]
  return [
    Math.min(0, Math.max(-BEFORE_KM, limits[0])),
    Math.max(path.length, Math.min(path.length + AFTER_KM, limits[1])),
  ]
}

export interface Site {
  place: Place
  stations: string[]
}

/** Where stations are. Receivers of one observatory share a site; unknown places are left out. */
export function sites(identifiers: string[], observatories: Observatory[]): Site[] {
  return observatories.flatMap(({ latitude, longitude, stations }) => {
    const here = stations.map((station) => station.identifier).filter((station) => identifiers.includes(station))
    const place: Place = [Number(latitude), Number(longitude)]
    return here.length && (place[0] || place[1]) ? [{ place, stations: here.sort() }] : []
  })
}

export interface Bar {
  event: MeteorEvent
  /** Seconds from the start of the first recording. */
  start: number
  /** Seconds of the whole recording, not only of the echo. Null when it is not known. */
  length: number | null
  /** Where the echo was found in the recording, on the same scale. Null when it was not measured. */
  echo: { begin: number; end: number; whole: boolean } | null
  /** When the reflection should come according to the cameras, on the same scale. */
  reflection: number | null
  /** When the measured shift of the head passed zero, on the same scale. */
  crossing: number | null
}

/** Recordings on a common time scale, which starts at `zero` (ms) and is `length` seconds long. */
export function recordingBars(
  { events, gmn, recording_lengths: lengths }: MultiStationEvent,
  report: MeteorReport | null,
): { bars: Bar[]; zero: number; length: number } {
  const zero = Math.min(...events.map((event) => eventTime(event).getTime()))
  const seconds = (time: number) => (time - zero) / 1000
  const bars = events.map((event): Bar => {
    const time = reflectionOf(event, gmn)?.reflection_time
    const station = report?.stations.find((other) => other.event === event.id)
    const measurement = station && bestMeasurement(station)
    const shift = report ? seconds(Date.parse(report.zero)) : 0
    return {
      event,
      start: seconds(eventTime(event).getTime()),
      length: lengths?.[event.id] ?? null,
      echo: station?.echo ? { ...station.echo, begin: shift + station.echo.begin, end: shift + station.echo.end } : null,
      reflection: time ? seconds(Date.parse(time)) : null,
      crossing: measurement ? shift + measurement.crossing : null,
    }
  })
  const ends = bars.map((bar) => Math.max(bar.start + (bar.length ?? 0), bar.echo?.end ?? 0, bar.reflection ?? 0, bar.crossing ?? 0))
  return { bars, zero, length: Math.max(...ends) || 1 }
}

export function reflectionOf(event: MeteorEvent, matches: GmnMatch[] | undefined) {
  return matches?.flatMap((match) => match.recordings).find((recording) => recording.event === event.id)
}

/** "± 3 µs", "± 12 ms" or "± 1.0 s". */
export function formatError(seconds: number): string {
  if (seconds < 0.0009995) return `± ${Math.max(1, Math.round(seconds * 1e6))} µs`
  return seconds < 0.9995 ? `± ${Math.round(seconds * 1000)} ms` : `± ${seconds.toFixed(1)} s`
}
