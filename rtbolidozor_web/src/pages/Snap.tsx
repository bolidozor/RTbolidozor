import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { previewUrl, snapshotsUrl, type StationSnapshots } from '../lib/api'
import { columnShift } from '../lib/snapshots'
import { formatDateTime, HOUR, MINUTE, parseUtc, toMinutes, toSeconds } from '../lib/time'
import { useJson } from '../lib/useJson'
import './Snap.css'
import { Icon, Notice, PageHead } from './ui'

function StationColumn({ station, time }: { station: StationSnapshots; time: Date }) {
  const { station_info: info, snapshots } = station
  const shift = columnShift(snapshots, time)
  return (
    <li className="card">
      <h2>{info.name}</h2>
      <p className="muted">{info.location}</p>
      <div className="frame">
        <div style={{ transform: `translateY(calc(var(--image) * ${shift}))` }}>
          {snapshots.map(
            (snapshot) =>
              snapshot.snap_file && (
                <img
                  key={snapshot.id}
                  src={previewUrl(snapshot.snap_file)}
                  alt={`${info.name}, ${formatDateTime(snapshot.timestamp)}`}
                />
              ),
          )}
        </div>
      </div>
    </li>
  )
}

export default function Snap() {
  const [params, setParams] = useSearchParams()
  const [hourAgo] = useState(() => new Date(Date.now() - HOUR))
  const time = parseUtc(params.get('time')) ?? hourAgo
  const { data: stations, loading, error } = useJson<StationSnapshots[]>(snapshotsUrl(time))

  const show = (next: Date) => setParams({ time: toSeconds(next) }, { replace: true })
  const move = (minutes: number) => show(new Date(time.getTime() + minutes * MINUTE))

  return (
    <div className="page snap-view">
      <PageHead title="Snapshots">
        The continuous signal of all stations side by side. Newer recordings are at the top, and the line marks the
        selected time.
      </PageHead>

      <div className="time-bar">
        <button type="button" className="button" aria-label="One minute earlier" onClick={() => move(-1)}>
          <Icon name="left" />
        </button>
        <label className="field">
          Time (UTC)
          <input
            type="datetime-local"
            value={toMinutes(time)}
            onChange={(e) => {
              const next = parseUtc(e.target.value)
              if (next) show(next)
            }}
          />
        </label>
        <button type="button" className="button" aria-label="One minute later" onClick={() => move(1)}>
          <Icon name="right" />
        </button>
      </div>

      {error && <Notice error>{error}</Notice>}
      {loading && !stations && <Notice>Loading…</Notice>}
      {!loading && stations?.length === 0 && (
        <Notice>No data for {formatDateTime(time.toISOString())}. Try another time.</Notice>
      )}
      {!!stations?.length && (
        <ul className="columns" aria-busy={loading} tabIndex={0} aria-label="Stations">
          {stations.map((station) => (
            <StationColumn key={station.station_info.identifier} station={station} time={time} />
          ))}
        </ul>
      )}
      <p className="muted">
        Stations do not record in step, so their snapshots may start up to a minute apart. The columns are shifted to
        line up in time.
      </p>
    </div>
  )
}
