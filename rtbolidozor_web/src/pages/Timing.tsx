import type { MultiStationEvent } from '../lib/api'
import { OTHER_COLOR, recordingBars } from '../lib/meteor'
import type { MeteorReport } from '../lib/report'
import { formatPreciseClock } from '../lib/time'
import './Timing.css'

interface Props {
  group: MultiStationEvent
  report: MeteorReport | null
  /** Colors by station identifier. */
  colors: Record<string, string>
  heading?: 'h2' | 'h3'
}

/** When each station recorded, and when the reflection came, on one time scale. */
export default function Timing({ group, report, colors, heading: Heading = 'h3' }: Props) {
  if (!group.events.length) return null
  const { bars, zero, length } = recordingBars(group, report)
  const percent = (seconds: number) => `${(Math.max(0, seconds) / length) * 100}%`
  const clock = (seconds: number) => formatPreciseClock(new Date(zero + seconds * 1000).toISOString())
  const signed = (seconds: number) => `${seconds < 0 ? '−' : '+'}${Math.abs(seconds).toFixed(3)} s`
  const color = (station: string) => colors[station] ?? OTHER_COLOR
  const measured = bars.some((bar) => bar.crossing !== null)
  const echoes = bars.some((bar) => bar.echo)
  const expected = bars.some((bar) => bar.reflection !== null)
  return (
    <section className="timing">
      <Heading>Recording times</Heading>
      <ul>
        {bars.map(({ event, start, length: seconds, echo, reflection, crossing }) => (
          <li key={event.id}>
            <span>{event.station.name}</span>
            <span className="numeric muted">{signed(start)}</span>
            <span className="track" aria-hidden="true">
              <span
                className="bar"
                style={{ left: percent(start), width: percent(seconds ?? 0), background: color(event.station.identifier) }}
              />
              {echo && (
                <span
                  className="echo"
                  style={{
                    left: percent(echo.begin),
                    width: percent(echo.end - echo.begin),
                    background: color(event.station.identifier),
                  }}
                />
              )}
              {reflection !== null && <span className="reflection" style={{ left: percent(reflection) }} />}
              {crossing !== null && <span className="passed" style={{ left: percent(crossing) }} />}
            </span>
            {crossing !== null && (
              <span className="numeric muted moment">
                Zero crossing {clock(crossing)}
                {reflection !== null && `, ${signed(crossing - reflection)} from the cameras`}
              </span>
            )}
          </li>
        ))}
      </ul>
      {(measured || expected) && (
        <p className="muted key">
          {measured && (
            <span>
              <span className="passed" aria-hidden="true" /> Measured zero crossing
            </span>
          )}
          {expected && (
            <span>
              <span className="reflection" aria-hidden="true" /> Expected from the cameras
            </span>
          )}
        </p>
      )}
      <p className="muted">
        Pale bars are whole recordings{echoes && ', the full color is the echo'}, on a scale of {length.toFixed(1)} s from the start of the first one. A recording
        starts a moment before the echo.
        {bars.some((bar) => bar.echo && !bar.echo.whole) && ' An echo that lasts to the end of the searched part can be longer.'}
        {bars.some((bar) => bar.length === null) && ' Where only the start is marked, the length is not known.'}
        {bars.some(({ event }) => !event.corrected_start_time) &&
          ' Times that are not corrected yet can be off by several seconds.'}
      </p>
    </section>
  )
}
