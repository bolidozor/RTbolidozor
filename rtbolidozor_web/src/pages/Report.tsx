import { useMemo, useState } from 'react'
import { formatDate } from '../lib/time'
import {
  bestMeasurement, CAMERA_COLOR, cameraPieces, commonExtent, fittedLine, formatSlope, hasPreciseTime, METHOD_COLORS,
  METHOD_NAMES, METHODS, type MeteorReport, type Method, type ReportStation,
} from '../lib/report'
import { useJson } from '../lib/useJson'
import DopplerPlot, { path, type Scale, type Zoom } from './DopplerPlot'
import './Report.css'
import { Notice } from './ui'

const WHOLE: Zoom = [0, 1]
type Layer = Method | 'cameras'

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

function StationRow({ station, folder, version, color, layers, separate, zoom, onZoom }: {
  station: ReportStation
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
          picture={`${folder}${pictures.files[file]}${version}`}
          height={230}
          zoom={zoom}
          onZoom={onZoom}
        >
          {(scale) => (
            <>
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

/** All stations on one time scale, so that the delays between them can be seen. */
function Together({ stations, colors }: { stations: ReportStation[]; colors: Record<string, string> }) {
  const [zoom, setZoom] = useState(WHOLE)
  const [hidden, setHidden] = useState<string[]>([])
  const measured = stations.filter(bestMeasurement)
  const extent = commonExtent(measured)
  if (!extent) return null
  const toggle = (name: string) => setHidden(hidden.includes(name) ? hidden.filter((h) => h !== name) : [...hidden, name])
  const imprecise = measured.filter((station) => !hasPreciseTime(station))
  return (
    <section>
      <h3>Head echo at all stations</h3>
      <p className="muted">
        The shift passes zero when the meteor flies through the reflection point of the station.
        {imprecise.length > 0 &&
          ` Without GPS time, so possibly shifted: ${imprecise.map((station) => station.name).join(', ')} (dashed).`}
      </p>
      <DopplerPlot label="Head echo at all stations" extent={extent} height={320} zoom={zoom} onZoom={setZoom}>
        {(scale) =>
          measured.filter((s) => !hidden.includes(s.station)).map((station) => {
            const best = bestMeasurement(station)!
            const color = colors[station.station]
            const [first] = fittedLine(best)
            return (
              <g key={station.event}>
                {best.points.map(([t, f]) => <circle key={t} cx={scale.x(t)} cy={scale.y(f)} r="1.8" fill={color} opacity="0.55" />)}
                <path
                  d={path([first, [best.crossing, 0]], scale)}
                  stroke={color}
                  strokeWidth="2"
                  strokeDasharray={hasPreciseTime(station) ? undefined : '7 5'}
                />
                <circle cx={scale.x(best.crossing)} cy={scale.y(0)} r="5" fill={color} className="crossing" />
              </g>
            )
          })
        }
      </DopplerPlot>
      <div className="layers" role="group" aria-label="Stations in the chart">
        {measured.map(({ station, name }) => (
          <button key={station} type="button" aria-pressed={!hidden.includes(station)} onClick={() => toggle(station)}>
            <span className="station-dot" style={{ background: colors[station] }} aria-hidden="true" /> {name}
          </button>
        ))}
        {zoom !== WHOLE && (
          <button type="button" onClick={() => setZoom(WHOLE)}>
            Show all
          </button>
        )}
      </div>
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

export default function Report({ url, colors }: { url: string; colors: Record<string, string> }) {
  const { data: report, error } = useJson<MeteorReport>(url)
  const [hidden, setHidden] = useState<Layer[]>([])
  const [zoom, setZoom] = useState(WHOLE)
  const [separate, setSeparate] = useState(() => window.innerWidth >= 700)
  const [folder, version] = useMemo(() => {
    const [address, query] = url.split('?')
    return [address.slice(0, address.lastIndexOf('/') + 1), query ? `?${query}` : '']
  }, [url])
  if (!report) return <Notice error={!!error}>{error ? `The report could not be loaded: ${error}` : 'Loading the report…'}</Notice>

  const layers: Layer[] = report.cameras ? [...METHODS, 'cameras'] : [...METHODS]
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
      <Together stations={report.stations} colors={colors} />
      {heard && <Table report={report} />}

      <div className="layers" role="group" aria-label="Lines in the pictures">
        {layers.map((layer) => (
          <button
            key={layer}
            type="button"
            aria-pressed={visible.has(layer)}
            onClick={() => setHidden(hidden.includes(layer) ? hidden.filter((h) => h !== layer) : [...hidden, layer])}
          >
            <span className="station-dot" style={{ background: layer === 'cameras' ? CAMERA_COLOR : METHOD_COLORS[layer] }} aria-hidden="true" />{' '}
            {layer === 'cameras' ? 'Cameras' : METHOD_NAMES[layer]}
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
      {report.stations.map((station) => (
        <StationRow
          key={station.event}
          station={station}
          folder={folder}
          version={version}
          color={colors[station.station]}
          layers={visible}
          separate={separate}
          zoom={zoom}
          onZoom={setZoom}
        />
      ))}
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
