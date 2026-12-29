import { describe, expect, it } from 'vitest'
import { event, gmnMatch, reportMarks, station } from '../test/data'
import type { Site } from './meteor'
import { distance, ellipsoid, gravesPoint, mainRanges, pathPoint, type Point, pointAt, ranges, reflections, stationPoint } from './space'

const events = ['AAA-R1', 'BBB-R1', 'CCC-R1'].map((name, i) => event(i + 1, '2026-12-27T10:15:09Z', station(name)))
const places: Site[] = [
  { place: [49.207173, 15.875988], stations: ['AAA-R1', 'BBB-R1'] },
  { place: [50.1274, 12.352591], stations: ['CCC-R1'] },
]

describe('geometry of the globe', () => {
  it('uses the real shape of the Earth', () => {
    expect(pointAt([0, 0]).map(Math.round)).toEqual([6378, 0, 0])
    expect(pointAt([90, 0], 100)[2]).toBeCloseTo(6456.752, 2)
  })

  it('gives the same signal paths as the backend', () => {
    // A meteor of 12 August 2026 with the lengths from gmn.py
    const path = {
      ...gmnMatch(events).trajectory, begin_latitude: 46.442024, begin_longitude: 7.246482, begin_height: 106.3101,
      end_latitude: 46.349192, end_longitude: 7.082211, end_height: 86.4259, length: 25.876244,
    }
    const length = (km: number, place: Site['place']) =>
      distance(gravesPoint, pathPoint(path, km)) + distance(pathPoint(path, km), stationPoint(place))
    expect(length(15.954862, [49.207173, 15.875988])).toBeCloseTo(925.85, 1)
    expect(length(19.327229, places[1].place)).toBeCloseTo(769.4, 1)
  })

  it('makes an ellipsoid of all places with the same length of the signal path', () => {
    const [from, to]: Point[] = [[0, 0, 0], [600, 0, 0]]
    const { center, axis, long, across } = ellipsoid(from, to, 1000)!
    expect([center, axis, long, across]).toEqual([[300, 0, 0], [1, 0, 0], 500, 400])
    for (const angle of [0, 0.7, 2]) {
      const point: Point = [300 + long * Math.cos(angle), 0, across * Math.sin(angle)]
      expect(distance(from, point) + distance(point, to)).toBeCloseTo(1000)
    }
    expect(ellipsoid(from, to, 599)).toBeNull()
  })

  it('has measured lengths only for stations with GPS time and a known place', () => {
    const marks = reportMarks(events)
    marks.stations[1].switches = marks.stations[0].switches
    const all = ranges(marks, places)
    expect(all.map(({ id }) => id)).toEqual(['1 0.6', '1 2.2', '3 0.6', '3 2.2'])
    expect(ranges(marks, places.slice(1)).map(({ station }) => station)).toEqual(['CCC-R1', 'CCC-R1'])
    expect(ranges(null, places)).toEqual([])
  })

  it('shows the most exact trusted length of each station first', () => {
    const marks = reportMarks(events)
    marks.stations[0].switches[1].error = 0.001
    marks.stations[2].switches.forEach((one) => (one.trusted = false))
    expect(mainRanges(ranges(marks, places))).toEqual(['1 2.2'])
  })

  it('knows where the stations heard the meteor', () => {
    const match = gmnMatch(events)
    const found = reflections(match, places)
    expect(found.map(({ station }) => station)).toEqual(['AAA-R1', 'BBB-R1', 'CCC-R1'])
    expect(distance(found[0].from, pathPoint(match.trajectory, 0))).toBeCloseTo(match.recordings[0].distance)
  })
})
