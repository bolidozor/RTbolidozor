import { describe, expect, it } from 'vitest'
import { event, gmnMatch, meteorReport, station } from '../test/data'
import { cameraPieces, commonExtent, fittedLine, headLines, ticks } from './report'

describe('report', () => {
  it('splits the camera curve without a gap', () => {
    expect(cameraPieces([[0, 30, false], [1, 20, true], [2, 10, true], [3, 0, false]])).toEqual([
      { seen: false, points: [[0, 30]] },
      { seen: true, points: [[0, 30], [1, 20], [2, 10]] },
      { seen: false, points: [[2, 10], [3, 0]] },
    ])
  })

  it('draws the fitted line through the crossing', () => {
    expect(fittedLine({ slope: 1000, error: 1, crossing: 2, points: [[1, 990], [1.5, 510]] })).toEqual([[1, 1000], [1.5, 500]])
  })

  it('covers all measured stations', () => {
    const events = ['A', 'B', 'C'].map((name, i) => event(i, '2026-12-27T10:15:09Z', station(name)))
    const extent = commonExtent(headLines(meteorReport(events), undefined, {}).lines)!
    expect(extent.begin).toBeCloseTo(0.27)
    expect(extent.end).toBeCloseTo(0.67)
    expect(extent.high).toBe(3000)
    expect(commonExtent([])).toBeNull()
  })

  const pair = [event(1, '2026-08-12T00:54:41.300Z'), event(2, '2026-08-12T00:54:41.300Z', station('BBB-R1'))]

  it('joins measured and expected lines of a station', () => {
    const report = meteorReport(pair, true)
    const { zero, lines } = headLines(report, gmnMatch(pair), {})
    expect(zero).toBe('2026-08-12T00:54:41.000Z')
    expect(lines.map((line) => [line.station, !!line.measurement, line.curve])).toEqual([
      ['AAA-R1', true, report.stations[0].cameras!.curve],
      ['BBB-R1', false, report.stations[1].cameras!.curve],
    ])
    // Around the measurement, not the whole second to both sides
    const extent = commonExtent(lines)!
    expect(extent.begin).toBeCloseTo(0.25)
    expect(extent.end).toBeCloseTo(0.74)
    expect([extent.low, extent.high]).toEqual([-1000, 3500])
  })

  it('puts curves from the match on the time scale of the report', () => {
    // The first station is reflected 0.4 s after the start of the path at 41.3 s
    const crossing = (lines: ReturnType<typeof headLines>['lines']) => lines[0].curve.find(([, f]) => Math.abs(f) === 0)![0]
    const match = gmnMatch(pair)
    const without = meteorReport(pair)
    expect(crossing(headLines(without, match, {}).lines)).toBeCloseTo(0.7)
    // Made before a station joined the match, but with the time shift of the same path
    const shifted = { ...without, cameras: { identifier: match.trajectory.identifier, speed: 60, time_shift: -0.5 } }
    expect(crossing(headLines(shifted, match, {}).lines)).toBeCloseTo(0.2)
  })

  it('shows whole expected curves when nothing is measured', () => {
    const { lines } = headLines(null, gmnMatch(pair), { 'BBB-R1': 'Second' })
    expect(lines.map((line) => line.name)).toEqual(['AAA-R1', 'Second'])
    const extent = commonExtent(lines)!
    expect(extent.begin).toBeCloseTo(-0.3)
    expect(extent.end).toBeCloseTo(1.95)
    expect([extent.low, extent.high]).toEqual([-2000, 2000])
    expect(headLines(null, undefined, {}).lines).toEqual([])
  })

  it('picks round ticks', () => {
    expect(ticks(-400, 3500, 5)).toEqual([0, 1000, 2000, 3000])
    expect(ticks(0.27, 0.67, 4)).toEqual([0.3, 0.4, 0.5, 0.6])
  })
})
