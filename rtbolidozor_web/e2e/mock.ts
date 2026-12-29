import type { Page } from '@playwright/test'
import type { MeteorEvent } from '../src/lib/api'
import { event, gmnMatch, group, meteorReport, reportMarks, observatory, page as pageOf, rating, REPORT_URL, snapshot, station, stationSnapshots, stats, timeStatistics } from '../src/test/data'

const NAMES = ['OBSUPICE-R6', 'OBSUPICE-R7', 'SVAKOV-R12', 'ZEBRAK-R4', 'NACHODSKO-R5', 'VALMEZ-R1', 'uFLU-R1']
const PLACES = [
  ['50.5075', '16.0119'],
  ['49.0683', '14.7150'],
  ['49.8833', '13.8967'],
  ['50.4167', '16.1630'],
  ['49.4640', '17.9740'],
  ['49.2045', '16.5970'],
]
const stations = NAMES.map((name) => ({ ...station(name), name: name.replace(/-R(\d+)$/, ' $1') }))

const observatories = PLACES.map(([latitude, longitude], i) => ({
  ...observatory(NAMES[i + 1].split('-')[0], [station(NAMES[i + 1], ['active', 'active', 'error', 'retired'][i % 4])]),
  latitude,
  longitude,
}))

const events: MeteorEvent[] = Array.from({ length: 40 }, (_, i) => ({
  ...event(i + 1, new Date(Date.UTC(2026, 11, 14, 1, 0, (i * 397) % 3600)).toISOString(), stations[i % 7]),
  duration: ((i * 37) % 23) / 10,
  metadata: { note: 'Checked by hand, a long echo with two parts', doppler: { speed_km_s: 59.1, method: 'chirp' } },
}))
const START = Date.UTC(2026, 7, 12, 21, 22, 41)
const heard: MeteorEvent[] = events.slice(1, 6).map((event, i) => ({
  ...event,
  obs_start_time: new Date(START + 1000).toISOString(),
  corrected_start_time: new Date(START + [0, 310, 140, 985, 420][i]).toISOString(),
  time_source: i === 3 ? 'ntp' : 'gps',
  time_error: i === 3 ? 0.4 : 0.000003,
  duration: [5.2, 3.1, 6.4, 4.4, 2.2][i],
}))
const groups = [
  { ...group('11111111-1111-4111-8111-111111111111', heard), gmn: [gmnMatch(heard, { optical_lead: 0.12 })], metadata: { shower: 'GEM', reviewed: true }, report: REPORT_URL, recording_lengths: Object.fromEntries(heard.map((event, i) => [event.id, 6.5 + i])), doppler_stations: 4, rating: rating({ stars: 4.3, automatic: 4, parts: { stations: 2, times: 0, cameras: 1.5, head: 0.5 }, votes: 3, votes_average: 4.5 }) },
  { ...group('22222222-2222-4222-8222-222222222222', events.slice(7, 9)), rating: rating({ stars: 0.5, automatic: 0.5, parts: { stations: 0, times: 0.5, cameras: 0, head: 0 } }) },
  group('33333333-3333-4333-8333-333333333333', events.slice(14, 17)),
]
/** Paths around the first one, every other uncertain. */
const matches = Array.from({ length: 24 }, (_, i) => {
  const match = gmnMatch(heard, { grade: i % 2 ? 'candidate' : 'confirmed' })
  const [north, east] = i ? [((i * 7) % 11) * 0.3 - 1, ((i * 5) % 13) * 0.6 - 2] : [0, 0]
  const { begin_latitude, begin_longitude, end_latitude, end_longitude } = match.trajectory
  return {
    ...match,
    multibolid: '11111111-1111-4111-8111-111111111111',
    trajectory: {
      ...match.trajectory,
      identifier: `path-${i}`,
      begin_latitude: begin_latitude + north,
      end_latitude: end_latitude + north,
      begin_longitude: begin_longitude + east,
      end_longitude: end_longitude + east,
    },
  }
})
const minute = (time: number, back: number) => new Date(time - back * 60_000).toISOString()

/** A stand-in for the PNG previews: a dark recording with one echo. */
const PREVIEW = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><rect width="640" height="480" fill="#0a0418"/>
<path d="M300 40C305 180 320 220 340 230" stroke="#a03078" stroke-width="7" fill="none"/>
<ellipse cx="420" cy="232" rx="110" ry="8" fill="#fe9f6d"/></svg>`

/** Answers everything the pages ask for, so that nothing leaves the computer. */
export async function mockBackend(page: Page) {
  await page.route(
    (url) => url.hostname !== 'localhost',
    (route) => route.abort(),
  )
  await page.route(/tile\.openstreetmap\.org/, (route) =>
    route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><path fill="#f2efe9" stroke="#ddd" d="M0 0h256v256H0z"/></svg>',
    }),
  )
  await page.route(/\/f\.png\?|\/rmob\/|\.webp/, (route) =>
    route.fulfill({ contentType: 'image/svg+xml', body: PREVIEW }),
  )
  await page.route(/report\.json/, (route) => route.fulfill({ json: { ...meteorReport(heard, true), zero: new Date(START + 1000).toISOString() } }))
  await page.route(/\/portal\/multibolid\/.*\/report\//, (route) => route.fulfill({ json: { allowed: true, possible: true, state: null, token: 'x' } }))
  await page.route(/marks\.json/, (route) => route.fulfill({ json: reportMarks(heard) }))
  await page.route(/\/api\/v1\//, (route) => {
    const url = new URL(route.request().url())
    const name = url.pathname.split('/')[3]
    const answers: Record<string, () => unknown> = {
      stats: () => ({ ...stats, station_totals: stations.map((s, i) => ({ station: s.identifier, name: s.name, count: 9000 - i * 1100 })) }),
      timeStatistics: () =>
        url.searchParams.has('station')
          ? Array.from({ length: 160 }, (_, i) =>
              timeStatistics(new Date(Date.now() - (168 - i) * 3_600_000).toISOString(), {
                sample_offset: i < 100 ? 3.9 + i * 0.004 : 0.1 + i * 0.004,
                system_offset: i > 60 && i < 70 ? null : 0.02 * Math.sin(i / 9),
              }),
            )
          : stations.map((s, i) =>
              timeStatistics('2026-12-14T01:00:00Z', { station: s.identifier, marks_on_utc: i !== 3, marks_rejected: i % 3 }),
            ),
      observatories: () => observatories,
      gmnMatch: () => pageOf(matches),
      events: () => pageOf(events),
      multiStationEvent: () => {
        const id = url.searchParams.get('id')
        return id ? pageOf(groups.filter((group) => group.id === id)) : pageOf(groups, { next: 'more' })
      },
      snapshots: () => {
        const [, y, mo, d, h, mi, s] = url.pathname.match(/(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)/)!.map(Number)
        const time = Date.UTC(y, mo - 1, d, h, mi, s)
        return stations.map((at, i) =>
          stationSnapshots(at, [-1, 0, 1, 2].map((back) => snapshot(i * 4 + back + 1, minute(time - i * 7000, back)))),
        )
      },
    }
    return route.fulfill({ json: answers[name]() })
  })
}
