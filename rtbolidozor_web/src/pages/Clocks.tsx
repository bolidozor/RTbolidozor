import { useMemo, useState } from 'react'
import ReactApexChart from 'react-apexcharts'
import { Link, useSearchParams } from 'react-router'
import { timeStatisticsUrl, type TimeStatistics } from '../lib/api'
import { offsetChart } from '../lib/charts'
import { formatOffset } from '../lib/clocks'
import { formatDateTime, HOUR } from '../lib/time'
import { useJson } from '../lib/useJson'
import './Clocks.css'
import { Notice, PageHead, Segmented } from './ui'

const PERIODS: [number, string][] = [
  [1, 'Day'],
  [7, 'Week'],
  [31, 'Month'],
]

function Overview({ rows, selected }: { rows: TimeStatistics[]; selected: string }) {
  return (
    <div className="card table" tabIndex={0} role="region" aria-label="Latest hour of every station">
      <table>
        <thead>
          <tr>
            <th scope="col">Station</th>
            <th scope="col">Sample time</th>
            <th scope="col">Drift</th>
            <th scope="col">System time</th>
            <th scope="col">GPS marks</th>
            <th scope="col">Timed recordings</th>
            <th scope="col">Hour (UTC)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.station} className={row.station === selected ? 'selected' : ''}>
              <th scope="row">
                <Link to={`/clocks?station=${encodeURIComponent(row.station)}`}>{row.station}</Link>
              </th>
              <td>{formatOffset(row.sample_offset)}</td>
              <td>{row.drift === null ? '—' : `${row.drift.toFixed(2)} ppm`}</td>
              <td>{formatOffset(row.system_offset)}</td>
              <td>
                {row.marks}
                {row.marks_rejected > 0 && ` (${row.marks_rejected} rejected)`}
                {!row.marks_on_utc && <span className="status warning">off UTC</span>}
              </td>
              <td>
                {row.recordings_gps} of {row.recordings}
              </td>
              <td>{row.hour.slice(0, 16).replace('T', ' ')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function OffsetCard({ title, note, rows, field }: {
  title: string
  note: string
  rows: TimeStatistics[]
  field: 'sample_offset' | 'system_offset'
}) {
  const chart = useMemo(() => offsetChart(rows, field, title), [rows, field, title])
  const isEmpty = rows.every((row) => row[field] === null)
  return (
    <section className="card">
      <h3>{title}</h3>
      <p className="muted">{note}</p>
      {isEmpty ? (
        <p>No GPS marks in this period.</p>
      ) : (
        <ReactApexChart type="line" height={260} options={chart.options} series={chart.series} />
      )}
    </section>
  )
}

function StationClocks({ station }: { station: string }) {
  const [days, setDays] = useState(7)
  const [now] = useState(() => Date.now())
  const { data, loading, error } = useJson<TimeStatistics[]>(
    timeStatisticsUrl(station, new Date(now - days * 24 * HOUR), new Date(now)),
  )
  const offUtc = data?.some((row) => !row.marks_on_utc)
  return (
    <>
      <div className="station-head">
        <h2>{station}</h2>
        <Segmented label="Period" options={PERIODS} value={days} onChange={setDays} />
      </div>
      {error && <Notice error>{error}</Notice>}
      {loading && !data && <Notice>Loading…</Notice>}
      {data?.length === 0 && <Notice>No calibrated hours in this period.</Notice>}
      {offUtc && (
        <Notice>
          The GPS marks of this station were not on whole ten seconds UTC. Offsets are measured from the marks, and
          recordings use the system time.
        </Notice>
      )}
      {!!data?.length && (
        <div className="charts" aria-busy={loading}>
          <OffsetCard
            title="Sample time minus GPS"
            note="Time counted from the samples. It jumps when the receiver software restarts."
            rows={data}
            field="sample_offset"
          />
          <OffsetCard
            title="System time minus GPS"
            note="Clock of the station computer, set over the internet (NTP)."
            rows={data}
            field="system_offset"
          />
        </div>
      )}
    </>
  )
}

export default function Clocks() {
  const [params] = useSearchParams()
  const { data, loading, error } = useJson<TimeStatistics[]>(timeStatisticsUrl())
  const station = params.get('station') ?? data?.[0]?.station
  const latest = data?.map((row) => row.hour).sort().at(-1)

  return (
    <div className="page clocks">
      <PageHead title="Station clocks">
        How far the two clocks of each station are from GPS. A plus means that the clock is ahead.
        {latest && ` Last calibrated hour: ${formatDateTime(latest).slice(0, 16)} UTC.`}
      </PageHead>
      {error && <Notice error>{error}</Notice>}
      {loading && <Notice>Loading…</Notice>}
      {data?.length === 0 && <Notice>No station has been calibrated yet.</Notice>}
      {!!data?.length && <Overview rows={data} selected={station ?? ''} />}
      {station && <StationClocks key={station} station={station} />}
    </div>
  )
}
