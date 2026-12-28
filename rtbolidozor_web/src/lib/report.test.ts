import { describe, expect, it } from 'vitest'
import { event, meteorReport, station } from '../test/data'
import { cameraPieces, commonExtent, fittedLine, ticks } from './report'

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
    const extent = commonExtent(meteorReport(events).stations)!
    expect(extent.begin).toBeCloseTo(0.27)
    expect(extent.end).toBeCloseTo(0.67)
    expect(extent.high).toBe(3000)
    expect(commonExtent([])).toBeNull()
  })

  it('picks round ticks', () => {
    expect(ticks(-400, 3500, 5)).toEqual([0, 1000, 2000, 3000])
    expect(ticks(0.27, 0.67, 4)).toEqual([0.3, 0.4, 0.5, 0.6])
  })
})
