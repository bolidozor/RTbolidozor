import { describe, expect, it } from 'vitest'
import { event, gmnMatch, group, observatory, station, meteorReport } from '../test/data'
import { extent, formatError, heightAt, OTHER_COLOR, placeAt, recordingBars, sites, stationColors } from './meteor'

const events = [event(1, '2026-12-27T10:15:00Z'), event(2, '2026-12-27T10:15:01.500Z', station('BBB-R1'))]
const path = gmnMatch(events).trajectory

describe('path of a meteor', () => {
  it('runs from the start to the end seen by cameras', () => {
    expect([heightAt(path, 0), heightAt(path, path.length)]).toEqual([118.2, 90])
    const [latitude, longitude] = placeAt(path, path.length / 2)
    expect(latitude).toBeCloseTo(47.7705)
    expect(longitude).toBeCloseTo(8.392)
  })

  it('is longer than what the cameras saw, but only where the backend looks for reflections', () => {
    expect(extent(path)).toEqual([-30, path.length + 20])
    const steep = { ...path, length: 40, begin_height: 130, end_height: 70 }
    const [start, end] = extent(steep)
    expect(heightAt(steep, start)).toBeCloseTo(140)
    expect(heightAt(steep, end)).toBeCloseTo(60)
    expect(extent({ ...path, end_height: path.begin_height })).toEqual([-30, path.length + 20])
    // Seen by cameras above the limit
    expect(extent({ ...path, begin_height: 150, end_height: 100 })[0]).toBe(0)
  })
})

it('gives every station one color whatever the order', () => {
  const colors = stationColors(['B', 'A', 'B'])
  expect(colors).toEqual(stationColors(['A', 'B']))
  expect(colors.A).not.toBe(colors.B)
  expect(stationColors([...'ABCDEFG']).G).toBe(OTHER_COLOR)
})

it('joins receivers of one observatory and leaves out unknown places', () => {
  const nowhere = { ...observatory('C', [station('C-R1')]), latitude: '0.000000', longitude: '0.000000' }
  const all = [observatory('A', [station('A-R2'), station('A-R1'), station('A-R9')]), observatory('B', [station('B-R1')]), nowhere]
  expect(sites(['A-R1', 'A-R2', 'C-R1'], all)).toEqual([{ place: [49.5, 15.25], stations: ['A-R1', 'A-R2'] }])
})

it('puts recordings, reflections and measured crossings on one scale', () => {
  const matched = { ...group('g', events), gmn: [gmnMatch(events.slice(0, 1))], recording_lengths: { [events[0].id]: 4 } }
  const report = { ...meteorReport(events), zero: events[0].obs_start_time }
  const { bars, zero, length } = recordingBars(matched, report)
  // The last station of the report has no head
  expect(bars.map(({ start, length, echo, reflection, crossing }) => [start, length, echo && Number(echo.end.toFixed(6)), reflection, crossing])).toEqual([
    [0, 4, 1.8, 0.4, 0.6],
    [1.5, null, null, null, null],
  ])
  expect([zero, length]).toEqual([Date.parse(events[0].obs_start_time), 4])
  // The length of the echo is no substitute for the length of the recording
  expect(recordingBars(group('g', events), null)).toMatchObject({ bars: [{ length: null, reflection: null, crossing: null }, {}], length: 1.5 })
})

it('writes errors in fitting units', () => {
  expect([0.0000004, 0.000003, 0.0123, 1].map(formatError)).toEqual(['± 1 µs', '± 3 µs', '± 12 ms', '± 1.0 s'])
})
