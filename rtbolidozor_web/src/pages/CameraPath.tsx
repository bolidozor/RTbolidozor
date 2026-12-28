import { useMemo } from 'react'
import ReactApexChart from 'react-apexcharts'
import type { GmnMatch } from '../lib/api'
import { dopplerChart } from '../lib/charts'
import { formatOffset } from '../lib/clocks'
import { formatPreciseClock } from '../lib/time'

const percent = (ratio: number | null) => (ratio === null ? 'not measurable' : `${Math.round(ratio * 100)} %`)

function doubt({ stations, speed_ratio }: GmnMatch) {
  if (stations < 3) return 'Only two stations heard it at the right time, so it may be a coincidence'
  if (speed_ratio !== null) return 'The speed measured from the echo differs from the cameras'
  return 'All reflections lie outside the part of the path that the cameras saw, so it may be a coincidence'
}

interface Props {
  match: GmnMatch
  colors?: Record<string, string>
  /** False where the page draws the expected shift together with the measured one. */
  doppler?: boolean
}

/** What the cameras of the Global Meteor Network know about a meteor that our stations heard. */
export default function CameraPath({ match, colors, doppler = true }: Props) {
  const { trajectory, recordings } = match
  const chart = useMemo(() => dopplerChart(match, colors), [match, colors])
  const facts: [string, string][] = [
    ['Shower', trajectory.shower || 'sporadic'],
    ['Speed', `${trajectory.initial_speed.toFixed(1)} km/s`],
    ['Height', `${trajectory.begin_height.toFixed(0)} to ${trajectory.end_height.toFixed(0)} km`],
    ['Length', `${trajectory.length.toFixed(0)} km`],
    ['Magnitude', trajectory.magnitude === null ? '—' : trajectory.magnitude.toFixed(1).replace('-', '−')],
    ['Cameras', String(trajectory.cameras)],
  ]
  return (
    <section className="camera-path" aria-label="Path seen by cameras">
      <h3>
        Seen by cameras{' '}
        {match.grade === 'confirmed' ? (
          <span className="status good" title="The speed measured from the echo agrees with the cameras">
            speed confirmed
          </span>
        ) : match.grade === 'candidate' ? (
          <span className="status warning" title={doubt(match)}>
            uncertain
          </span>
        ) : (
          <span className="status warning" title="Time and place agree, the speed could not be measured from the echo">
            probable
          </span>
        )}
      </h3>
      <dl>
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd className="numeric">{value}</dd>
          </div>
        ))}
      </dl>
      {match.optical_lead !== null && (
        <p>The first reflection point lies {match.optical_lead.toFixed(2)} s before the part that the cameras saw.</p>
      )}
      {doppler && (
        <>
          <h4>Expected Doppler shift of the head</h4>
          <p className="muted">
            Computed from the camera path, by time from its start. Dashed where the cameras did not see the meteor.
          </p>
          <ReactApexChart type="line" height={260} options={chart.options} series={chart.series} />
        </>
      )}
      <details>
        <summary>Reflections and measured speed</summary>
        <div className="scroll" tabIndex={0} role="region" aria-label="Reflections at every station">
          <table>
            <thead>
              <tr>
                <th>Station</th>
                <th>Reflection (UTC)</th>
                <th>Height</th>
                <th>Speed against cameras</th>
                <th>Time against cameras</th>
              </tr>
            </thead>
            <tbody>
              {recordings.map((recording) => (
                <tr key={recording.event} className="numeric">
                  <td>{recording.station}</td>
                  <td>{formatPreciseClock(recording.reflection_time)}</td>
                  <td>{recording.height.toFixed(1)} km</td>
                  <td>{percent(recording.speed_ratio)}</td>
                  <td>{formatOffset(recording.time_shift)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      <p className="muted source">
        Path {trajectory.identifier}: <a href="https://globalmeteornetwork.org/data/">Global Meteor Network</a>,{' '}
        <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
      </p>
    </section>
  )
}
