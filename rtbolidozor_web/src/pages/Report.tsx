import { useMemo, useState } from 'react'
import type { GmnMatch, MultiStationEvent } from '../lib/api'
import { formatDate } from '../lib/time'
import {
  bestMeasurement, CAMERA_COLOR, cameraPieces, fittedLine, formatSlope, hasPreciseTime, METHOD_COLORS,
  METHOD_NAMES, METHODS, type MeteorReport, type Method, type ReportStation,
} from '../lib/report'
import { SWITCH_COLOR, type ReportMarks } from '../lib/marks'
import { useJson } from '../lib/useJson'
import { GRADIENT, SCALE } from '../lib/viridis'
import HeadChart, { ExpectedHead } from './HeadChart'
import DopplerPlot, { path, type Scale, type Zoom } from './DopplerPlot'
import Marks, { MarkLines } from './Marks'
import './Report.css'
import Timing from './Timing'
import { Notice } from './ui'

const WHOLE: Zoom = [0, 1]
type Layer = Method | 'cameras' | 'switches'
const LAYER_NAMES: Record<Layer, string> = { ...METHOD_NAMES, cameras: 'Cameras', switches: 'GRAVES switches' }
const LAYER_COLORS: Record<Layer, string> = { ...METHOD_COLORS, cameras: CAMERA_COLOR, switches: SWITCH_COLOR }

function CameraCurve({ station, scale }: { station: ReportStation; scale: Scale }) {
  return cameraPieces(station.cameras?.curve ?? []).map(({ seen, points }, i) => (
    <path key={i} d={path(points, scale)} stroke={CAMERA_COLOR} strokeWidth="2" strokeDasharray={seen ? '8 5' : '2 5'} fill="none" />
  ))
}

function Measured({ station, method, scale, dots }: { station: ReportStation; method: Method; scale: Scale; dots?: boolean }) {
  const measurement = station.head?.methods[method]
  if (!measurement) return null
  const color = METHOD_COLORS[method]
  return (
    <>
      {dots &&
        measurement.points.map(([t, f]) => <circle key={t} cx={scale.x(t)} cy={scale.y(f)} r="1.6" fill={color} opacity="0.7" />)}
      <path d={path(fittedLine(measurement), scale)} stroke={color} strokeWidth="2" fill="none" />
    </>
  )
}

function StationRow({ station, marks, folder, version, color, layers, separate, zoom, onZoom }: {
  station: ReportStation
  marks: ReportMarks | null
  folder: string
  version: string
  color?: string
  layers: Set<Layer>
  /** Every method in its own picture, or only all of them in one. */
  separate: boolean
  zoom: Zoom
  onZoom: (zoom: Zoom) => void
}) {
  const { pictures } = station
  const plot = (title: string, file: Method, methods: Method[]) =>
    pictures && (
      <figure key={title}>
        <figcaption>{title}</figcaption>
        <DopplerPlot
          label={`${title}, ${station.name}`}
          extent={pictures}
          decibels={pictures.decibels}
          picture={`${folder}${pictures.files[file]}${version}`}
          height={230}
          zoom={zoom}
          onZoom={onZoom}
        >
          {(scale) => (
            <>
              {marks && (
                <MarkLines
                  marks={marks}
                  station={marks.stations.find((other) => other.event === station.event)}
                  extent={pictures}
                  scale={scale}
                  switches={layers.has('switches')}
                  receiver={layers.has('switches')}
                />
              )}
              {layers.has('cameras') && <CameraCurve station={station} scale={scale} />}
              {methods.filter((method) => layers.has(method)).map((method) => (
                <Measured key={method} station={station} method={method} scale={scale} dots={methods.length === 1} />
              ))}
            </>
          )}
        </DopplerPlot>
      </figure>
    )
  return (
    <section className="report-station">
      <h3>
        <span className="station-dot" style={{ background: color }} aria-hidden="true" /> {station.name}
      </h3>
      {!pictures && <p className="muted">The recording is missing or its time is not calibrated yet.</p>}
      {pictures && !station.head && <p className="muted">No echo of the head was found, the pictures show the same moment.</p>}
      {pictures && (
        <div className="panels">
          {separate && METHODS.map((method) => plot(METHOD_NAMES[method], method, [method]))}
          {plot('All methods', 'spectrogram', [...METHODS])}
        </div>
      )}
    </section>
  )
}

function Table({ report }: { report: MeteorReport }) {
  const crossings = report.stations.flatMap((s) => (hasPreciseTime(s) ? (bestMeasurement(s)?.crossing ?? []) : []))
  const first = crossings.length ? Math.min(...crossings) : null
  return (
    <div className="scroll" tabIndex={0} role="region" aria-label="Measured values">
      <table>
        <thead>
          <tr>
            <th>Station</th>
            <th>Reflection</th>
            {METHODS.map((method) => (
              <th key={method}>{METHOD_NAMES[method]} [kHz/s]</th>
            ))}
            {report.cameras && (
              <>
                <th>Cameras [kHz/s]</th>
                <th>Speed</th>
              </>
            )}
          </tr>
        </thead>
        <tbody>
          {report.stations.map((station) => {
            const best = bestMeasurement(station)
            const { cameras } = station
            return (
              <tr key={station.event}>
                <td>{station.name}</td>
                <td>
                  {!best
                    ? '—'
                    : first !== null && hasPreciseTime(station)
                      ? `+${((best.crossing - first) * 1000).toFixed(1)} ms`
                      : `${best.crossing.toFixed(2)} s, not GPS`}
                </td>
                {METHODS.map((method) => {
                  const measurement = station.head?.methods[method]
                  return <td key={method}>{measurement ? formatSlope(measurement) : '—'}</td>
                })}
                {report.cameras && (
                  <>
                    <td>{cameras?.slope === undefined ? '—' : (cameras.slope / 1000).toFixed(2)}</td>
                    <td>{cameras?.speed === undefined ? '—' : `${cameras.speed.toFixed(1)} km/s`}</td>
                  </>
                )}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

interface Props {
  url: string
  group: MultiStationEvent
  colors: Record<string, string>
  names: Record<string, string>
  match?: GmnMatch
}

export default function Report({ url, group, colors, names, match }: Props) {
  const { data: report, error } = useJson<MeteorReport>(url)
  const [hidden, setHidden] = useState<Layer[]>([])
  const [zoom, setZoom] = useState(WHOLE)
  const [separate, setSeparate] = useState(() => window.innerWidth >= 700)
  const [folder, version] = useMemo(() => {
    const [address, query] = url.split('?')
    return [address.slice(0, address.lastIndexOf('/') + 1), query ? `?${query}` : '']
  }, [url])
  // It can be missing in reports made before the end of 2026, so an error is not shown
  const { data: marks } = useJson<ReportMarks>(`${folder}marks.json${version}`)
  if (!report) {
    if (!error) return <Notice>Loading the report…</Notice>
    return (
      <>
        <Notice error>The report could not be loaded: {error}</Notice>
        {match ? (
          <ExpectedHead group={group} match={match} colors={colors} names={names} />
        ) : (
          <div className="card">
            <Timing group={group} report={null} colors={colors} heading="h2" />
          </div>
        )}
      </>
    )
  }

  const layers: Layer[] = [...METHODS]
  if (report.cameras) layers.push('cameras')
  if (marks) layers.push('switches')
  const visible = new Set(layers.filter((layer) => !hidden.includes(layer)))
  const heard = report.stations.some(bestMeasurement)

  return (
    <section className="card report" aria-label="Report">
      <h2>Echo of the head</h2>
      <p className="muted">
        Before the reflection the meteor comes closer, so its echo starts at a higher frequency and falls. The slope
        depends on the speed and on the path.
        {report.cameras
          ? ` Speeds are computed from the slope and the camera path; the cameras measured ${report.cameras.speed.toFixed(1)} km/s.`
          : ' Without a camera path the slope cannot be turned into a speed.'}
        {report.cameras?.time_shift != null &&
          ` The camera times are shifted by ${report.cameras.time_shift.toFixed(3).replace('-', '−')} s, the same for all stations.`}
      </p>
      {!heard && <p>No station recorded a measurable echo of the head.</p>}
      <HeadChart group={group} report={report} match={match} colors={colors} names={names} />
      {heard && <Table report={report} />}

      <div className="layers" role="group" aria-label="Lines in the pictures">
        {layers.map((layer) => (
          <button
            key={layer}
            type="button"
            aria-pressed={visible.has(layer)}
            onClick={() => setHidden(hidden.includes(layer) ? hidden.filter((h) => h !== layer) : [...hidden, layer])}
          >
            <span className="station-dot" style={{ background: LAYER_COLORS[layer] }} aria-hidden="true" />{' '}
            {LAYER_NAMES[layer]}
          </button>
        ))}
        <button type="button" onClick={() => setSeparate(!separate)}>
          {separate ? 'One picture per station' : 'A picture for each method'}
        </button>
        {zoom !== WHOLE && (
          <button type="button" onClick={() => setZoom(WHOLE)}>
            Show all
          </button>
        )}
      </div>
      <p className="muted color-scale">
        Noise <span style={{ background: GRADIENT }} aria-hidden="true" /> {Math.round(SCALE[1])} dB above noise or more
      </p>
      {report.stations.map((station) => (
        <StationRow
          key={station.event}
          station={station}
          marks={marks}
          folder={folder}
          version={version}
          color={colors[station.station]}
          layers={visible}
          separate={separate}
          zoom={zoom}
          onZoom={setZoom}
        />
      ))}
      {marks && <Marks report={report} marks={marks} match={match} folder={folder} version={version} colors={colors} />}
      <p className="muted">
        Times are in seconds from {report.zero.slice(11, 19)} UTC. Drag sideways in a picture to zoom in, double click to
        return. Errors are statistical only. Made {formatDate(report.made_at)}.
      </p>
      <div className="actions">
        <a href={url} className="button" download={`${report.id}.json`}>
          Download data
        </a>
        <button type="button" className="button" onClick={() => window.print()}>
          Print or save as PDF
        </button>
      </div>
    </section>
  )
}
