import { useState } from 'react'
import type { GmnMatch, MultiStationEvent } from '../lib/api'
import { OTHER_COLOR } from '../lib/meteor'
import { cameraPieces, commonExtent, fittedLine, headLines, type HeadLine, type MeteorReport } from '../lib/report'
import Timing from './Timing'
import DopplerPlot, { path, type Scale, type Zoom } from './DopplerPlot'

const WHOLE: Zoom = [0, 1]

function Expected({ line, color, scale }: { line: HeadLine; color: string; scale: Scale }) {
  return cameraPieces(line.curve).map(({ seen, points }, i) => (
    <path
      key={i}
      d={path(points, scale)}
      stroke={color}
      strokeWidth="1.5"
      strokeDasharray={seen ? '7 4' : '1.5 4'}
      fill="none"
      className="expected"
    />
  ))
}

function Measured({ line, color, scale }: { line: HeadLine; color: string; scale: Scale }) {
  const { measurement, precise } = line
  if (!measurement) return null
  const [first] = fittedLine(measurement)
  return (
    <>
      {measurement.points.map(([t, f]) => (
        <circle key={t} cx={scale.x(t)} cy={scale.y(f)} r="1.8" fill={color} opacity="0.55" />
      ))}
      <path d={path([first, [measurement.crossing, 0]], scale)} stroke={color} strokeWidth="2.5" className="measured" />
      <circle
        cx={scale.x(measurement.crossing)}
        cy={scale.y(0)}
        r="5"
        fill={precise ? color : '#000'}
        stroke={precise ? undefined : color}
        className={precise ? 'crossing' : 'crossing imprecise'}
      />
    </>
  )
}

interface Props {
  group: MultiStationEvent
  report: MeteorReport | null
  match?: GmnMatch
  colors: Record<string, string>
  /** Station names by identifier. */
  names: Record<string, string>
}

/**
 * The echo of the head at all stations on one time scale: what they measured and what
 * the camera path predicts, each station in its color. Works with only one of the two.
 * The times of the recordings are beside it.
 */
export default function HeadChart({ group, report, match, colors, names }: Props) {
  const [zoom, setZoom] = useState(WHOLE)
  const [hidden, setHidden] = useState<string[]>([])
  const { zero, lines } = headLines(report, match, names)
  const extent = commonExtent(lines)
  const timing = <Timing group={group} report={report} colors={colors} />
  if (!extent) return timing

  const measured = lines.some((line) => line.measurement)
  const expected = lines.some((line) => line.curve.length)
  const imprecise = lines.filter((line) => line.measurement && !line.precise)
  const color = (line: HeadLine) => colors[line.station] ?? OTHER_COLOR
  const shows = (name: string) => !hidden.includes(name)
  const button = (key: string, label: string, dot?: string) => (
    <button
      key={key}
      type="button"
      aria-pressed={shows(key)}
      onClick={() => setHidden(shows(key) ? [...hidden, key] : hidden.filter((h) => h !== key))}
    >
      {dot && <span className="station-dot" style={{ background: dot }} aria-hidden="true" />} {label}
    </button>
  )
  const visible = lines.filter((line) => shows(line.station))
  const stations = lines.filter((line, i) => lines.findIndex((other) => other.station === line.station) === i)

  return (
    <div className="beside">
      <section>
        <h3>Doppler shift at all stations</h3>
        <p className="muted">
          {measured && 'Solid lines with points are measured. '}
          {expected && 'Dashed lines are expected from the camera path, dotted where the cameras did not see the meteor. '}
          The shift passes zero when the meteor flies through the reflection point of the station. Times are in seconds from{' '}
          {zero.slice(11, 19)} UTC.
          {imprecise.length > 0 &&
            ` Measured without GPS time, so possibly shifted: ${imprecise.map((line) => line.name).join(', ')} (hollow circle).`}
        </p>
        <DopplerPlot label="Doppler shift at all stations" extent={extent} height={360} zoom={zoom} onZoom={setZoom}>
          {(scale) => (
            <>
              {shows('#expected') &&
                visible.map((line) => <Expected key={line.event} line={line} color={color(line)} scale={scale} />)}
              {shows('#measured') &&
                visible.map((line) => <Measured key={line.event} line={line} color={color(line)} scale={scale} />)}
            </>
          )}
        </DopplerPlot>
        <div className="layers" role="group" aria-label="Lines in the chart">
          {measured && expected && (
            <>
              {button('#measured', 'Measured')}
              {button('#expected', 'Expected')}
            </>
          )}
          {stations.map((line) => button(line.station, line.name, color(line)))}
          {zoom !== WHOLE && (
            <button type="button" onClick={() => setZoom(WHOLE)}>
              Whole chart
            </button>
          )}
        </div>
      </section>
      {timing}
    </div>
  )
}

/** The chart alone, while there are no measurements. */
export function ExpectedHead(props: Omit<Props, 'report'>) {
  return (
    <section className="card report" aria-label="Expected echo of the head">
      <h2>Echo of the head</h2>
      <p className="muted">There are no measurements to show, so this is only the shift expected from the camera path.</p>
      <HeadChart report={null} {...props} />
    </section>
  )
}
