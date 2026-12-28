import { lazy, Suspense, useState } from 'react'
import { Link, Navigate, useSearchParams } from 'react-router'
import { previewUrl, type MultiStationEvent, type Page } from '../lib/api'
import { multibolidLink } from '../lib/meteor'
import { formatClock, formatDate, formatPreciseClock, parseUtc, toSeconds } from '../lib/time'
import { eventsLink, timeSource } from '../lib/timeline'
import { useJson } from '../lib/useJson'
import GroupCounts from './GroupCounts'
import MetadataList from './MetadataList'
import MultibolidTable from './MultibolidTable'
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

const MINIMUMS = ['1', '2', '3', '4', '5']

/** Chooses the lowest number of something; an empty value means any. */
function Minimum({ label, value, highest, onChange }: { label: string; value: string; highest?: string; onChange: (value: string) => void }) {
  return (
    <label className="field">
      {label}
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">Any</option>
        {MINIMUMS.map((number) => (
          <option key={number} value={number}>
            {number === highest ? number : `${number} or more`}
          </option>
        ))}
      </select>
    </label>
  )
}

type View = 'cards' | 'table'
const PAGE_SIZE: Record<View, number> = { cards: 10, table: 50 }
const REMEMBERED = 'multibolid-view'

/** The view from the address, otherwise the one used last. */
function chosenView(address: string | null): View {
  let view = address
  try {
    view ??= localStorage.getItem(REMEMBERED)
  } catch {
    // Storage can be blocked
  }
  return view === 'table' ? 'table' : 'cards'
}

function List() {
  const [params, setParams] = useSearchParams()
  const page = Math.max(1, Math.floor(Number(params.get('page'))) || 1)
  const withCameras = params.get('gmn') === '1'
  const view = chosenView(params.get('view'))
  const minimum = (name: string) => MINIMUMS.find((number) => number === params.get(name)) ?? ''
  const stars = minimum('stars')
  const doppler = minimum('doppler')
  const query = new URLSearchParams({ page: String(page), ...(withCameras && { gmn: '1' }), doppler: '1' })
  if (stars) query.set('min_stars', stars)
  if (doppler) query.set('min_doppler', doppler)
  if (view === 'table') {
    query.set('page_size', String(PAGE_SIZE.table))
    // The table does not draw the expected shifts
    query.set('curves', '0')
  }
  const { data, loading, error } = useJson<Page<MultiStationEvent>>(`/api/v1/multiStationEvent/?${query}`)

  /** Changes the given parameters and keeps the others; null removes one. */
  const change = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) next.delete(key)
      else next.set(key, value)
    }
    setParams(next)
  }
  const show = (next: View) => {
    try {
      localStorage.setItem(REMEMBERED, next)
    } catch {
      // It still works, only without remembering
    }
    // Pages have different lengths, so go to the one with the event that is now first
    const first = (page - 1) * PAGE_SIZE[view]
    change({ view: next, page: String(Math.floor(first / PAGE_SIZE[next]) + 1) })
  }
  const goTo = (target: number) => {
    change({ page: String(target) })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
  const pagination = (
    <div className="pagination">
      <button type="button" className="button" disabled={loading || page <= 1} onClick={() => goTo(page - 1)}>
        <Icon name="left" /> Newer
      </button>
      <span className="muted">
        Page {page}
        {data && ` of ${Math.max(1, Math.ceil(data.count / PAGE_SIZE[view]))}`}
      </span>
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
          onChange={(only) => change({ gmn: only ? '1' : null, page: null })}
        />
        <Minimum
          label="Stars"
          highest="5"
          value={stars}
          onChange={(value) => change({ stars: value || null, page: null })}
        />
        <Minimum
          label="Stations with Doppler"
          value={doppler}
          onChange={(value) => change({ doppler: value || null, page: null })}
        />
        <Segmented
          label="View"
          options={[
            ['cards', 'Pictures'],
            ['table', 'Table'],
          ]}
          value={view}
          onChange={show}
        />
        {withCameras && (
          <a href="/api/v1/gmnMatch.csv" className="button" download>
            Download CSV
          </a>
        )}
      </div>
      {data && data.count > 0 && (
        <p className="muted numeric" role="status">
          {data.count.toLocaleString('en')} {data.count === 1 ? 'event' : 'events'}
        </p>
      )}
      {loading && !data && <Notice>Loading…</Notice>}
      {error && <Notice error>{error}</Notice>}
      {!loading && data?.results.length === 0 && (
        <Notice>{stars || doppler ? 'No events match these filters.' : withCameras ? 'No events seen by cameras yet.' : 'No multi-station events yet.'}</Notice>
      )}
      {view === 'table'
        ? !!data?.results.length && <MultibolidTable groups={data.results} />
        : data?.results.map((group) => <Group key={group.id} group={group} />)}
      {pagination}
    </div>
  )
}
