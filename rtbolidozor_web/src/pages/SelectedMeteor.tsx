import { useState } from 'react'
import { Link } from 'react-router'
import { previewUrl, type GmnMatch, type MeteorEvent, type MultiStationEvent, type Page } from '../lib/api'
import { multibolidLink, stationColors } from '../lib/meteor'
import { formatDateTime } from '../lib/time'
import { useJson } from '../lib/useJson'
import Grade from './Grade'
import Stars from './Stars'
import { Icon } from './ui'

/** A small picture of a recording, larger after a click. */
function Picture({ event, station }: { event: MeteorEvent | undefined; station: string }) {
  const [large, setLarge] = useState(false)
  const [failed, setFailed] = useState(false)
  if (!event) return <div className="picture" />
  if (!event.met_file || failed) return <div className="picture muted">No picture</div>
  return (
    <button type="button" className="picture" aria-pressed={large} title={large ? 'Smaller' : 'Larger'} onClick={() => setLarge(!large)}>
      <img src={previewUrl(event.met_file)} alt={`Detection by ${station}`} onError={() => setFailed(true)} />
    </button>
  )
}

/** The meteor selected on the map: its recordings, with stations in the colors of their lines, and its rating. */
export default function SelectedMeteor({ match, onClose }: { match: GmnMatch; onClose: () => void }) {
  const { trajectory, multibolid } = match
  const colors = stationColors(match.recordings.map(({ station }) => station))
  const url = multibolid ? `/api/v1/multiStationEvent/?${new URLSearchParams({ id: multibolid, curves: '0' })}` : null
  const { data, loading, error } = useJson<Page<MultiStationEvent>>(url)
  const group = loading ? undefined : data?.results[0]
  return (
    <section className="selected-meteor" aria-label="Selected meteor">
      <header>
        <h2 className="numeric">{formatDateTime(trajectory.time)}</h2>
        {multibolid && (
          <Link to={multibolidLink(multibolid)} className="button">
            Details
          </Link>
        )}
        <button type="button" className="button close" aria-label="Close" onClick={onClose}>
          <Icon name="close" />
        </button>
      </header>
      <p>
        {trajectory.shower || 'sporadic'}, {trajectory.initial_speed.toFixed(1)} km/s,{' '}
        {trajectory.begin_height.toFixed(0)} to {trajectory.end_height.toFixed(0)} km high, {trajectory.cameras} cameras{' '}
        <Grade match={match} />
      </p>
      {group && <Stars group={group} />}
      <ul aria-label="Heard by">
        {match.recordings.map(({ event, station }) => (
          <li key={event}>
            {(loading || group) && <Picture event={group?.events.find(({ id }) => id === event)} station={station} />}
            <i style={{ background: colors[station] }} /> {station}
          </li>
        ))}
      </ul>
      {error && <p className="muted">The pictures could not be loaded.</p>}
    </section>
  )
}
