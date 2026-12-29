import type { GmnMatch, GmnTrajectory } from './api'
import { pathLength, type ReportMarks, type Switch } from './marks'
import { GRAVES, type Place, type Site } from './meteor'

/** Kilometres from the centre of the Earth: towards 0° N 0° E, 0° N 90° E and the North Pole. */
export type Point = [x: number, y: number, z: number]

// WGS84
const AXIS = 6378.137
const ECCENTRICITY2 = 0.00669437999014

// The same heights above sea in km as in gmn_geometry.py and gmn.py
const GRAVES_HEIGHT = 0.2
const STATION_HEIGHT = 0.4

const radians = (degrees: number) => (degrees * Math.PI) / 180

export function pointAt([latitude, longitude]: Place, height = 0): Point {
  const [lat, lon] = [radians(latitude), radians(longitude)]
  const n = AXIS / Math.sqrt(1 - ECCENTRICITY2 * Math.sin(lat) ** 2)
  return [
    (n + height) * Math.cos(lat) * Math.cos(lon),
    (n + height) * Math.cos(lat) * Math.sin(lon),
    (n * (1 - ECCENTRICITY2) + height) * Math.sin(lat),
  ]
}

export const gravesPoint = pointAt(GRAVES, GRAVES_HEIGHT)
export const stationPoint = (place: Place) => pointAt(place, STATION_HEIGHT)

export const distance = (a: Point, b: Point) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])

/** A place on the straight path of a meteor, in km from the start of the seen part. It can be outside that part. */
export function pathPoint(path: GmnTrajectory, km: number): Point {
  const begin = pointAt([path.begin_latitude, path.begin_longitude], path.begin_height)
  const end = pointAt([path.end_latitude, path.end_longitude], path.end_height)
  const part = km / distance(begin, end)
  return begin.map((value, i) => value + (end[i] - value) * part) as Point
}

/** All places from which a signal between two points flies the same way: an ellipse turned around its long axis. */
export interface Ellipsoid {
  center: Point
  /** Unit vector from the first point to the second. */
  axis: Point
  /** Half of the long axis and the radius across it, in km. */
  long: number
  across: number
}

/** Null when the points are further from each other than the signal flew. */
export function ellipsoid(from: Point, to: Point, km: number): Ellipsoid | null {
  const straight = distance(from, to)
  if (km <= straight) return null
  return {
    center: from.map((value, i) => (value + to[i]) / 2) as Point,
    axis: from.map((value, i) => (to[i] - value) / straight) as Point,
    long: km / 2,
    across: Math.sqrt(km ** 2 - straight ** 2) / 2,
  }
}

/** One measured length of a signal path and where it could have been reflected. */
export interface Range {
  id: string
  station: string
  measured: Switch
  km: number
  shape: Ellipsoid
}

/** Lengths measured at the switches of GRAVES. Stations without exact time or a known place have none. */
export function ranges(marks: ReportMarks | null, places: Site[]): Range[] {
  return (marks?.stations ?? []).flatMap((station) => {
    const place = places.find((site) => site.stations.includes(station.station))?.place
    if (!place) return []
    return station.switches.flatMap((measured) => {
      const length = pathLength(station, measured)
      const shape = length && ellipsoid(gravesPoint, stationPoint(place), length.km)
      return shape ? [{ id: `${station.event} ${measured.grid}`, station: station.station, measured, km: length.km, shape }] : []
    })
  })
}

/** The most exact trusted length of each station. Its others differ only by a few km and would cover each other. */
export function mainRanges(all: Range[]): string[] {
  return [...new Set(all.map(({ station }) => station))].flatMap((station) => {
    const own = all.filter((one) => one.station === station && one.measured.trusted)
    return own.length ? [own.reduce((best, one) => (one.measured.error < best.measured.error ? one : best)).id] : []
  })
}

/** Places on the path from which each station heard the meteor, computed from the cameras. */
export function reflections(match: GmnMatch, places: Site[]): { station: string; from: Point; to: Point }[] {
  return match.recordings.flatMap(({ station, distance }) => {
    const place = places.find((site) => site.stations.includes(station))?.place
    return place ? [{ station, from: pathPoint(match.trajectory, distance), to: stationPoint(place) }] : []
  })
}
