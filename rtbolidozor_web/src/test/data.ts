import type {
  DataFile,
  MeteorEvent,
  MultiStationEvent,
  Observatory,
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
    date_from: '2014-05-06T07:08:09+00:00',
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
    monthly_norm: range(12),
    weekly_norm: range(52),
    monthly_abs: range(12, (i) => i * 100),
    weekly_abs: range(52, (i) => i * 100),
    n_years: 11,
  },
  hourly_year: { total: range(24), by_station: { 'AAA-R1': range(24, () => 5) } },
  hourly_month: { total: range(24, () => 1), by_station: {} },
  duration_hist: { labels: ['0.0-0.5s', '0.5-1.0s'], counts: [10, 3] },
  frequency_hist: { labels: ['100-200Hz', '200-300Hz'], counts: [4, 6] },
  station_totals: [
    { station: 'AAA-R1', name: 'Station AAA-R1', count: 5 },
    { station: 'BBB-R1', name: 'Station BBB-R1', count: 9 },
  ],
}
