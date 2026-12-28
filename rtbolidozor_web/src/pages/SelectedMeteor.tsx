import { Link } from 'react-router'
import type { GmnMatch } from '../lib/api'
import { multibolidLink, stationColors } from '../lib/meteor'
import { formatDateTime } from '../lib/time'
import Grade from './Grade'
import { Icon } from './ui'

/** The meteor selected on the map, with stations in the colors of their lines. */
export default function SelectedMeteor({ match, onClose }: { match: GmnMatch; onClose: () => void }) {
  const { trajectory, multibolid } = match
  const stations = [...new Set(match.recordings.map(({ station }) => station))]
  const colors = stationColors(stations)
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
      <ul aria-label="Heard by">
        {stations.map((station) => (
          <li key={station}>
            <i style={{ background: colors[station] }} /> {station}
          </li>
        ))}
      </ul>
    </section>
  )
}
