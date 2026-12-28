import type { MultiStationEvent, Rating } from '../lib/api'
import './Stars.css'

const STARS = '★★★★★'

function votesText({ votes }: Rating) {
  if (!votes) return 'automatic'
  return `${votes} ${votes === 1 ? 'vote' : 'votes'}`
}

/** The rating of a multi-station event with a link to the page in the portal where people vote. */
export default function Stars({ group, details }: { group: MultiStationEvent; details?: boolean }) {
  const { rating } = group
  if (!rating || group.status === 'cancelled') return null
  const { stars, automatic, parts, votes, votes_average: average } = rating
  return (
    <div className="rating">
      <p>
        <span className="stars" role="img" aria-label={`Rating ${stars.toFixed(1)} of 5 stars`}>
          <span aria-hidden="true">{STARS}</span>
          <span aria-hidden="true" className="full" style={{ width: `${stars * 20}%` }}>
            {STARS}
          </span>
        </span>{' '}
        <strong className="numeric">{stars.toFixed(1)}</strong> <span className="muted">{votesText(rating)}</span>{' '}
        <a href={`/portal/multibolid/${group.id}/`}>Rate</a>
      </p>
      {details && (
        <p className="muted">
          Automatic rating {automatic.toFixed(1)}: stations {parts.stations.toFixed(1)}, verified times{' '}
          {parts.times.toFixed(1)}, cameras {parts.cameras.toFixed(1)}, head echo {parts.head.toFixed(1)}.
          {average !== null &&
            ` People gave ${average.toFixed(1)} on average (${votes}). The automatic rating counts as two votes.`}
        </p>
      )}
    </div>
  )
}
