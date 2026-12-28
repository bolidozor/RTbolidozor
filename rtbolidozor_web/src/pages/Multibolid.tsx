import { lazy, Suspense, useState } from 'react'
import { Link, Navigate, useSearchParams } from 'react-router'
import { previewUrl, type MultiStationEvent, type Page } from '../lib/api'
import { multibolidLink } from '../lib/meteor'
import { formatClock, formatDate, formatPreciseClock, parseUtc, toSeconds } from '../lib/time'
import { eventsLink, timeSource } from '../lib/timeline'
import { useJson } from '../lib/useJson'
import GroupCounts from './GroupCounts'
import MetadataList from './MetadataList'
import Stars from './Stars'
import './Multibolid.css'
import { GroupStatus, Icon, Notice, PageHead, Segmented } from './ui'

const CameraPath = lazy(() => import('./CameraPath'))

function Group({ group }: { group: MultiStationEvent }) {
  const [zoom, setZoom] = useState(false)
  const { events, timestamp } = group

  return (
    <article className="card">
      <header>
        <div>
          <h2 className="numeric">
            <Link to={multibolidLink(group.id)}>{formatClock(timestamp)} UTC</Link>
          </h2>
          <p className="muted">
            {formatDate(timestamp)} <GroupStatus group={group} />
          </p>
          <Stars group={group} />
          <GroupCounts group={group} />
        </div>
        <div className="actions">
          <Link to={multibolidLink(group.id)} className="button">
            Details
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

/** The list, or for addresses from before events had their own pages, the page of one event. */
export default function Multibolid() {
  const [params] = useSearchParams()
  const id = params.get('id')
  return id ? <Navigate to={multibolidLink(id)} replace /> : <List />
}

function List() {
  const [params, setParams] = useSearchParams()
  const page = Math.max(1, Math.floor(Number(params.get('page'))) || 1)
  const withCameras = params.get('gmn') === '1'
  const filter: Record<string, string> = withCameras ? { gmn: '1' } : {}
  const query = new URLSearchParams({ page: String(page), ...filter, doppler: '1' })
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
      {loading && !data && <Notice>Loading…</Notice>}
      {error && <Notice error>{error}</Notice>}
      {!loading && data?.results.length === 0 && (
        <Notice>{withCameras ? 'No events seen by cameras yet.' : 'No multi-station events yet.'}</Notice>
      )}
      {data?.results.map((group) => (
        <Group key={group.id} group={group} />
      ))}
      {pagination}
    </div>
  )
}
