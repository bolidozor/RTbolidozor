import { describe, expect, it } from 'vitest'
import { event, reportMarks, station } from '../test/data'
import { formatLength, shifts, switchLines } from './marks'

const events = ['AAA-R1', 'BBB-R1', 'CCC-R1'].map((name, i) => event(i + 1, '2026-12-27T10:15:09Z', station(name)))

describe('switches of GRAVES', () => {
  it('are lines on the measured time, elsewhere on the grid', () => {
    const marks = reportMarks(events)
    const times = (i: number, begin: number, end: number) =>
      switchLines(marks, marks.stations[i], begin, end).map(({ time, measured }) => [Number(time.toFixed(4)), Boolean(measured)])
    expect(times(0, -1.5, 4)).toEqual([[-1, false], [0.6029, true], [2.2029, true], [3.8, false]])
    expect(times(0, 0.6028, 0.603)).toEqual([[0.6029, true]])
    expect(times(1, 0, 1)).toEqual([[0.6, false]])
  })

  it('give the length of the signal path only with an exact clock', () => {
    const [first, second] = reportMarks(events).stations
    const one = { grid: 0.6, delay: 3.144, error: 0.022, trusted: true }
    expect(formatLength(first, one)).toBe('929 ± 7 km')
    expect(formatLength(first, { ...one, delay: 2.552, trusted: false })).toBe('751 km ?')
    expect(formatLength(second, one)).toBeNull()
  })

  it('are compared only where both stations heard the same one', () => {
    const marks = reportMarks(events)
    const [first, , third] = marks.stations
    third.switches = [{ ...third.switches[1], delay: 3.5 }]
    first.switches[1].delay = 3.0
    let found = shifts(marks)
    expect(found.reference).toBe(first)
    expect(found.shifts.map(({ shift }) => shift)).toEqual([0, 0.5])
    first.switches[1].trusted = false
    third.switches.push({ grid: 3.8, delay: 3.5, error: 0.01, trusted: true })
    found = shifts(marks)
    expect(found.reference).toBe(third)
    expect(found.shifts.map(({ shift }) => shift)).toEqual([null, 0])
    marks.stations.forEach((one) => (one.switches = []))
    expect(shifts(marks)).toEqual({ reference: null, shifts: [] })
  })
})
