import type { ReportMarks } from '../lib/marks'
import type { MeteorReport, ReportStation } from '../lib/report'
import type {
  DataFile,
  MeteorEvent,
  GmnMatch,
  MultiStationEvent,
  Observatory,
  Rating,
  Snapshot,
  Station,
  StationSnapshots,
  Stats,
  TimeStatistics,
} from '../lib/api'

export function station(identifier: string, status = 'active'): Station {
  return { identifier, name: `Station ${identifier}`, location: 'Somewhere', observatory: 'OBS', status }
}

export function observatory(identifier: string, stations: Station[]): Observatory {
  return {
    identifier,
    name: `Observatory ${identifier}`,
    location: 'Czech Republic',
    latitude: '49.500000',
    longitude: '15.250000',
    stations,
  }
}

export function file(name: string): DataFile {
  return { id: name, name, link: `http://space.astro.cz/bolidozor/${name}` }
}

export function event(id: number, time: string, at = station('AAA-R1')): MeteorEvent {
  const name = `${id}_${at.identifier}`
  return {
    id,
    obs_start_time: time,
    corrected_start_time: null,
    time_source: null,
    time_error: null,
    peak_frequency: 26543.21,
    magnitude: 1.2345,
    duration: 0.5,
    station: at,
    met_file: file(`${name}_met.fits`),
    raw_file: file(`${name}_raws.fits`),
  }
}

export function group(id: string, events: MeteorEvent[]): MultiStationEvent {
  return { id, timestamp: events[0].obs_start_time, status: 'precise', events }
}

export function rating(more: Partial<Rating> = {}): Rating {
  return { stars: 3.5, automatic: 3.5, parts: { stations: 1.5, times: 0.5, cameras: 1.5, head: 0 }, votes: 0, votes_average: null, ...more }
}

export function gmnMatch(events: MeteorEvent[], more: Partial<GmnMatch> = {}): GmnMatch {
  const start = Date.parse(events[0].obs_start_time)
  return {
    trajectory: {
      identifier: '20261227101500_AbCdE', time: new Date(start).toISOString(), begin_latitude: 48.061, begin_longitude: 8.572,
      begin_height: 118.2, end_latitude: 47.48, end_longitude: 8.212, end_height: 90,
      initial_speed: 60.51, length: 76.5, shower: 'PER', magnitude: -2.72, cameras: 5,
    },
    grade: 'confirmed', stations: events.length, speed_ratio: 1.01, time_shift: 0.045, outside_optical: false,
    optical_lead: null,
    recordings: events.map((event, i) => ({
      event: event.id, station: event.station.identifier, distance: 48 + 3 * i, height: 100.5 - i, signal_path: 900 + 30 * i,
      reflection_time: new Date(start + 400 + 250 * i).toISOString(), head_measured: i === 0,
      speed_ratio: i ? null : 1.01, time_shift: i ? null : 0.045,
      curve: Array.from({ length: 41 }, (_, k) => {
        const seconds = (k - 20) / 20
        return [seconds, Math.round(-2600 * Math.tanh(seconds / 1.2)), seconds + 0.4 + 0.25 * i >= 0]
      }),
    })),
    ...more,
  }
}

export const REPORT_URL = '/storage/multibolids/2026/12/abc/report.json?v=1'

/** A report where every next station hears the meteor 20 ms later and the last one hears no head. */
export function meteorReport(events: MeteorEvent[], cameras = false): MeteorReport {
  const stations = events.map(({ id, station }, i): ReportStation => {
    const crossing = 0.6 + 0.02 * i
    const measurement = (slope: number) => ({
      slope, error: 30, crossing,
      points: Array.from({ length: 60 }, (_, k): [number, number] => [crossing - 0.3 + k * 0.0045, slope * (0.3 - k * 0.0045)]),
    })
    const heard = i < events.length - 1
    return {
      station: station.identifier, name: station.name, event: id, time_source: i === 1 ? 'ntp' : 'gps', time_error: 0.000003,
      echo: heard ? { begin: crossing - 0.3, end: crossing + 1.2 + i, whole: true } : null,
      head: heard ? { strength: 60, noise: 8, methods: { spectrogram: measurement(8760), iq: measurement(8800) } } : null,
      cameras: cameras
        ? { reflection: crossing, slope: 8330, speed: 61.9, curve: [[crossing - 0.9, 6700, false], [crossing - 0.3, 2450, true], [crossing, 0, true], [crossing + 0.5, -4000, true]] }
        : null,
      pictures: {
        begin: crossing - 0.45, end: crossing + 0.25, low: -400, high: 3500,
        files: { spectrogram: `${station.identifier}_s.webp`, wavelet: `${station.identifier}_w.webp`, iq: `${station.identifier}_i.webp` },
      },
    }
  })
  return {
    id: 'abc', made_at: '2026-12-28T10:00:00+00:00', zero: '2026-08-12T00:54:41+00:00', stations,
    cameras: cameras ? { identifier: '20260812005441_SVviP', speed: 60.3, time_shift: -0.543 } : null,
  }
}

export const MARKS_URL = REPORT_URL.replace('report.json', 'marks.json')

/** Marks to `meteorReport`: every next station hears the switches 0.1 ms later, the second one has no GPS time. */
export function reportMarks(events: MeteorEvent[]): ReportMarks {
  return {
    first: 0.6, period: 1.6,
    stations: events.map(({ id, station }, i) => ({
      station: station.identifier, name: station.name, event: id, gps: i !== 1, direct: 2.4,
      switches: i === 1 ? [] : [0.6, 2.2].map((grid) => ({ grid, delay: 2.9 + 0.1 * i + grid / 100, error: 0.012, trusted: true })),
      late: null, lost: i ? [] : [0.9, 1.4], marks: [], pulses: i ? [] : [0.2, 0.3, 3.1],
      picture: { begin: -0.5 - 0.2 * i, end: 5, low: -1000, high: 3500, decibels: [-3.6, 30.4], file: `${station.identifier}_whole.webp` },
    })),
  }
}

export function page<T>(results: T[], more: Partial<{ count: number; next: string }> = {}) {
  return { count: results.length, next: null, previous: null, results, ...more }
}

export function snapshot(id: number, timestamp: string): Snapshot {
  return { id, station: 'AAA-R1', timestamp, duration: 60000, snap_file: file(`${id}_snap.fits`) }
}

export function stationSnapshots(at: Station, snapshots: Snapshot[]): StationSnapshots {
  return { station_info: at, snapshots }
}

const range = (length: number, value = (i: number) => i) => Array.from({ length }, (_, i) => value(i))

export function timeStatistics(hour: string, values: Partial<TimeStatistics> = {}): TimeStatistics {
  return {
    station: 'AAA-R1',
    hour,
    sample_offset: 3.9217,
    sample_scatter: 0.000003,
    drift: 1.1,
    system_offset: -0.012,
    system_scatter: 0.02,
    marks: 40,
    marks_rejected: 0,
    marks_on_utc: true,
    recordings: 55,
    recordings_gps: 55,
    ...values,
  }
}

export const stats: Stats = {
  generated_at: '2026-12-27T00:00:00+00:00',
  summary: {
    total_events: 12345,
    total_multibolid: 678,
    active_stations_5year: 30,
    active_stations_year: 20,
    active_stations_month: 10,
    avg_duration: 1.234,
    date_to: '2026-12-27T00:00:00+00:00',
  },
  daily: {
    dates: range(366).map((i) => new Date(Date.UTC(2025, 11, 27 + i)).toISOString().slice(0, 10)),
    total: range(366),
    by_station: { 'AAA-R1': range(366, (i) => i * 2) },
  },
  weekly_5y: {
    weeks: range(261).map((i) => new Date(Date.UTC(2021, 11, 27 + 7 * i)).toISOString().slice(0, 10)),
    total: range(261),
    by_station: {},
  },
  annual_profile: {
    monthly_index: range(12, (i) => 0.5 + i / 12),
    weekly_index: range(52, (i) => 0.5 + i / 52),
  },
  hourly_year: { total: range(24), by_station: { 'AAA-R1': range(24, () => 5) } },
  hourly_month: { total: range(24, () => 1), by_station: {} },
  duration_hist: { labels: ['0.0-0.5s', '0.5-1.0s'], counts: [10, 3] },
  frequency_hist: { labels: ['100-200Hz', '200-300Hz'], counts: [4, 6] },
  station_totals: [
    { station: 'AAA-R1', name: 'Station AAA-R1', count: 5 },
    { station: 'BBB-R1', name: 'Station BBB-R1', count: 9 },
  ],
  day_counts: {
    daily: {
      dates: range(366).map((i) => new Date(Date.UTC(2025, 11, 27 + i)).toISOString().slice(0, 10)),
      multibolids: { total: range(366, (i) => i % 40), by_station: { 'AAA-R1': range(366, (i) => i % 7) } },
      stations: range(366, (i) => 3 + (i % 5)),
    },
    weekly: {
      dates: range(261).map((i) => new Date(Date.UTC(2021, 11, 27 + 7 * i)).toISOString().slice(0, 10)),
      multibolids: { total: range(261, (i) => i % 90), by_station: {} },
      stations: range(261, (i) => 2.5 + (i % 6)),
    },
  },
}
