import { lazy, Suspense, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { previewUrl, type MultiStationEvent, type Page } from '../lib/api'
import { formatClock, formatDate, formatPreciseClock, parseUtc, toSeconds } from '../lib/time'
import { eventsLink, timeSource } from '../lib/timeline'
import { useJson } from '../lib/useJson'
import MetadataList from './MetadataList'
import './Multibolid.css'
import { Icon, Notice, PageHead, Segmented } from './ui'

const CameraPath = lazy(() => import('./CameraPath'))

function Group({ group }: { group: MultiStationEvent }) {
  const [zoom, setZoom] = useState(false)
  const { events, timestamp } = group

  return (
    <article className="card">
      <header>
        <div>
          <h2 className="numeric">{formatClock(timestamp)} UTC</h2>
          <p className="muted">
            {formatDate(timestamp)}, {events.length} station{events.length === 1 ? '' : 's'}{' '}
            {group.status === 'preliminary' && (
              <span className="status warning" title="The times are not calibrated yet, stations may change">
                preliminary
              </span>
            )}
            {group.status === 'cancelled' && <span className="status bad">cancelled</span>}
          </p>
          {group.status === 'cancelled' && (
            <p>After the time calibration, fewer than three stations heard this at the same moment.</p>
          )}
        </div>
        <div className="actions">
          <Link to={`/multibolid?id=${group.id}`} className="button" aria-label="Permalink" title="Permalink">
            <Icon name="link" />
          </Link>
          <button type="button" className="button" aria-pressed={zoom} onClick={() => setZoom(!zoom)}>
            {zoom ? 'Smaller' : 'Larger'}
          </button>
          <Link to={`/snapView?time=${toSeconds(parseUtc(timestamp)!)}`} className="button">
            Snapshots
          </Link>
          {events.length > 0 && (
            <Link to={eventsLink(group)} className="button">
              Open in events
            </Link>
          )}
        </div>
      </header>

      <ul className={`recordings ${zoom ? 'zoom' : ''}`} tabIndex={0} aria-label="Recordings">
        {events.map((event) => (
          <li key={event.id}>
            {event.met_file && (
              <img
                src={previewUrl(event.met_file)}
                alt={`Detection by ${event.station.name}`}
                className="recording"
                loading="lazy"
              />
            )}
            <strong>{event.station.name}</strong>
            {event.duration !== null && <span className="muted numeric"> {event.duration.toFixed(2)} s</span>}
          </li>
        ))}
      </ul>

      {group.gmn?.map((match) => (
        <Suspense key={match.trajectory.identifier} fallback={<Notice>Loading…</Notice>}>
          <CameraPath match={match} />
        </Suspense>
      ))}

      <MetadataList metadata={group.metadata} />

      <details>
        <summary>Times and files</summary>
        <table>
          <thead>
            <tr>
              <th>Station</th>
              <th>Start (UTC)</th>
              <th>Time from</th>
              <th>Length</th>
              <th>FITS</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event) => (
              <tr key={event.id}>
                <td>{event.station.identifier}</td>
                <td className="numeric">
                  {event.corrected_start_time
                    ? formatPreciseClock(event.corrected_start_time)
                    : formatClock(event.obs_start_time)}
                </td>
                <td>{timeSource(event)}</td>
                <td className="numeric">{event.duration !== null ? `${event.duration.toFixed(3)} s` : '—'}</td>
                <td>
                  {event.met_file && <a href={event.met_file.link}>met</a>}{' '}
                  {event.raw_file && <a href={event.raw_file.link}>raw</a>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </article>
  )
}

export default function Multibolid() {
  const [params, setParams] = useSearchParams()
  const id = params.get('id')
  const page = Math.max(1, Math.floor(Number(params.get('page'))) || 1)
  const withCameras = params.get('gmn') === '1'
  const filter: Record<string, string> = withCameras ? { gmn: '1' } : {}
  const query = new URLSearchParams(id ? { id } : { page: String(page), ...filter })
  const { data, loading, error } = useJson<Page<MultiStationEvent>>(`/api/v1/multiStationEvent/?${query}`)

  const goTo = (target: number) => {
    setParams({ page: String(target), ...filter })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
  const pagination = (
    <div className="pagination">
      <button type="button" className="button" disabled={loading || page <= 1} onClick={() => goTo(page - 1)}>
        <Icon name="left" /> Newer
      </button>
      <span className="muted">Page {page}</span>
      <button type="button" className="button" disabled={loading || !data?.next} onClick={() => goTo(page + 1)}>
        Older <Icon name="right" />
      </button>
    </div>
  )

  return (
    <div className="page multibolid-view">
      <PageHead title="Multi-station events">Meteors that several stations heard at the same moment.</PageHead>
      {id && <Link to="/multibolid">Show all multi-station events</Link>}
      {!id && (
        <div className="filters">
          <Segmented
            label="Show"
            options={[
              [false, 'All'],
              [true, 'Seen by cameras'],
            ]}
            value={withCameras}
            onChange={(only) => setParams(only ? { gmn: '1' } : {})}
          />
          {withCameras && (
            <a href="/api/v1/gmnMatch.csv" className="button" download>
              Download CSV
            </a>
          )}
        </div>
      )}
      {loading && !data && <Notice>Loading…</Notice>}
      {error && <Notice error>{error}</Notice>}
      {!loading && data?.results.length === 0 && (
        <Notice>{id ? 'This event was not found.' : withCameras ? 'No events seen by cameras yet.' : 'No multi-station events yet.'}</Notice>
      )}
      {data?.results.map((group) => (
        <Group key={group.id} group={group} />
      ))}
      {!id && pagination}
    </div>
  )
}
