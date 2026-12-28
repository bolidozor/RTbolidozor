import { describe, expect, it } from 'vitest'
import { event, group, observatory, snapshot, station, timeStatistics } from '../test/data'
import { eventsUrl, fitsUrl, previewUrl, snapshotsUrl } from './api'
import { formatOffset, offsetSeries } from './clocks'
import { columnShift } from './snapshots'
import { rmobUrl, sortObservatories, statusClass } from './stations'
import { formatAge, formatClock, formatDate, formatDateTime, parseUtc, toMinutes } from './time'
import { axisTicks, dotSize, eventsLink, parseWindow, position, timelineRows } from './timeline'

const time = (value: string) => parseUtc(value)!

describe('time', () => {
  it('reads times without a zone as UTC', () => {
    expect(time('2026-12-27T10:00').toISOString()).toBe('2026-12-27T10:00:00.000Z')
    expect(time('2026-12-27T10:00:00Z').toISOString()).toBe('2026-12-27T10:00:00.000Z')
    expect(time('2026-12-27T10:00:00+01:00').toISOString()).toBe('2026-12-27T09:00:00.000Z')
  })

  it('returns null for anything that is not a time', () => {
    for (const value of [null, undefined, '', 'nonsense', '2026-13-45T00:00']) expect(parseUtc(value)).toBeNull()
  })

  it('formats times', () => {
    const iso = '2026-12-27T10:20:30.456Z'
    expect(toMinutes(time(iso))).toBe('2026-12-27T10:20')
    expect(formatDateTime(iso)).toBe('2026-12-27 10:20:30 UTC')
    expect(formatDateTime(null)).toBe('—')
    expect(formatDate(iso)).toBe('2026-12-27')
    expect(formatClock(iso)).toBe('10:20:30')
  })

  it.each([
    ['2026-12-27T11:30:00Z', 'just now'],
    ['2026-12-27T07:00:00Z', '5h ago'],
    ['2026-12-24T07:00:00Z', '3d ago'],
  ])('formats the age of %s as %s', (iso, age) => {
    expect(formatAge(iso, Date.parse('2026-12-27T12:00:00Z'))).toBe(age)
  })
})

describe('addresses', () => {
  const file = { id: '1', name: 'a.fits', link: 'http://space.astro.cz/bolidozor/A/a b.fits' }

  it('asks for snapshots in the format the backend reads', () => {
    expect(snapshotsUrl(time('2026-12-27T10:20:30.456'))).toBe('/api/v1/snapshots/20261227T102030/')
  })

  it('asks for events in a window', () => {
    const params = new URL(eventsUrl(time('2026-12-27T10:00'), time('2026-12-27T11:00')), 'http://x').searchParams
    expect(params.get('from')).toBe('2026-12-27T10:00:00.000Z')
    expect(params.get('to')).toBe('2026-12-27T11:00:00.000Z')
  })

  it('points to previews and FITS files', () => {
    expect(previewUrl(file)).toBe(`/f.png?${file.link}`)
    expect(new URL(fitsUrl(file), 'http://x').searchParams.get('url')).toBe(file.link)
  })
})

describe('timeline', () => {
  const window = parseWindow('2026-12-27T10:00', '2026-12-27T11:00')!

  it('accepts only windows that end after they start', () => {
    expect(parseWindow('2026-12-27T10:00', '2026-12-27T10:00')).toBeNull()
    expect(parseWindow('2026-12-27T10:00', null)).toBeNull()
    expect(parseWindow('x', '2026-12-27T10:00')).toBeNull()
  })

  it('places times in the window and keeps them inside', () => {
    expect(position(time('2026-12-27T10:15'), window)).toBe(25)
    expect(position(time('2026-12-27T09:00'), window)).toBe(0)
    expect(position(time('2026-12-27T12:00'), window)).toBe(100)
  })

  it('sizes dots by duration', () => {
    expect([null, 0, 1, 100].map(dotSize)).toEqual([6, 6, 14, 28])
  })

  it('groups events by station, sorted by name, and prefers corrected times', () => {
    const corrected = { ...event(3, '2026-12-27T10:15:00Z'), corrected_start_time: '2026-12-27T10:30:00Z' }
    const rows = timelineRows(
      [event(1, '2026-12-27T10:15:00Z', station('BBB-R1')), event(2, '2026-12-27T10:45:00Z'), corrected],
      window,
    )
    expect(rows.map((row) => row.station.identifier)).toEqual(['AAA-R1', 'BBB-R1'])
    expect(rows[0].dots.map((dot) => [dot.event.id, dot.pct])).toEqual([[2, 75], [3, 50]])
  })

  it('labels the axis', () => {
    expect(axisTicks(window).map((tick) => tick.label)).toEqual([
      '12-27 10:00',
      '12-27 10:15',
      '12-27 10:30',
      '12-27 10:45',
      '12-27 11:00',
    ])
  })

  it('links a multi-station event to a window five minutes around it', () => {
    const link = eventsLink(group('g', [event(1, '2026-12-27T10:15:00Z'), event(2, '2026-12-27T10:14:00Z')]))
    expect(decodeURIComponent(link)).toBe('/events?from=2026-12-27T10:09&to=2026-12-27T10:20&selected=1,2')
  })
})

describe('snapshots', () => {
  const stack = [snapshot(2, '2026-12-27T10:01:00Z'), snapshot(1, '2026-12-27T10:00:00Z')]

  it('puts the selected time in the middle of the frame', () => {
    expect(columnShift(stack, time('2026-12-27T10:01:30'))).toBe(1)
    expect(columnShift(stack, time('2026-12-27T10:00:30'))).toBe(0)
  })

  it('does not lose a time in the short gap before the next snapshot', () => {
    expect(columnShift(stack, time('2026-12-27T10:02:01'))).toBe(0.5)
  })

  it('leaves the stack in place when no snapshot covers the time', () => {
    expect(columnShift(stack, time('2026-12-27T12:00'))).toBe(0)
    expect(columnShift([], time('2026-12-27T12:00'))).toBe(0)
  })
})

describe('clocks', () => {
  it('writes offsets in seconds or milliseconds', () => {
    expect([3.92172, -0.0123, 0, 12.34, 0.0996, null].map(formatOffset)).toEqual([
      '+3.922 s',
      '−12 ms',
      '0 ms',
      '+12.3 s',
      '+0.100 s',
      '—',
    ])
  })

  it('breaks the line where hours are missing', () => {
    const rows = ['10', '11', '14'].map((hour) => timeStatistics(`2026-12-27T${hour}:00:00Z`, { system_offset: 0.01 }))
    expect(offsetSeries(rows, 'system_offset').map(([, value]) => value)).toEqual([0.01, 0.01, null, 0.01])
  })
})

describe('stations', () => {
  it('sorts observatories with an active station first, from Z to A', () => {
    const observatories = [
      observatory('A', [station('A-R1')]),
      observatory('B', [station('B-R1', 'retired')]),
      observatory('C', [station('C-R1', 'error'), station('C-R2')]),
      observatory('D', []),
    ]
    expect(sortObservatories(observatories).map((o) => o.identifier)).toEqual(['C', 'A', 'D', 'B'])
  })

  it('names the RMOB chart of the current month', () => {
    expect(rmobUrl('OBSUPICE-R6', new Date('2026-03-01T00:00:00Z'))).toMatch(/\/OBSUPICE-R6_032026\.svg$/)
  })

  it('has a look for every state the backend knows', () => {
    expect(statusClass('active')).toBe('good')
    const states = ['inactive', 'offline', 'error', 'maintenance', 'pending', 'retired', 'replaced']
    for (const state of states) expect(statusClass(state)).not.toBe('')
    expect(statusClass('unknown')).toBe('')
  })
})
