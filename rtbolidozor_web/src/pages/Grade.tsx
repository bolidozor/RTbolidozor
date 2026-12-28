import type { GmnMatch } from '../lib/api'

function doubt({ stations, speed_ratio }: GmnMatch) {
  if (stations < 3) return 'Only two stations heard it at the right time, so it may be a coincidence'
  if (speed_ratio !== null) return 'The speed measured from the echo differs from the cameras'
  return 'All reflections lie outside the part of the path that the cameras saw, so it may be a coincidence'
}

/** How sure it is that our stations heard the meteor that the cameras saw. */
export default function Grade({ match }: { match: GmnMatch }) {
  if (match.grade === 'confirmed') {
    return (
      <span className="status good" title="The speed measured from the echo agrees with the cameras">
        speed confirmed
      </span>
    )
  }
  return match.grade === 'candidate' ? (
    <span className="status warning" title={doubt(match)}>
      uncertain
    </span>
  ) : (
    <span className="status warning" title="Time and place agree, the speed could not be measured from the echo">
      probable
    </span>
  )
}
