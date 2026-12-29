import { useState } from 'react'
import type { GmnMatch } from '../lib/api'
import { OTHER_COLOR } from '../lib/meteor'
import {
  formatLength, KM_PER_MS, LAG, pathLength, shifts, switchLines, type ReportMarks, type StationMarks, type Switch,
} from '../lib/marks'
import type { Extent, MeteorReport } from '../lib/report'
import DopplerPlot, { type Scale, type Zoom } from './DopplerPlot'
import './Marks.css'

const WHOLE: Zoom = [0, 1]
// The lines leave out the carrier, so that the echo stays visible
const CARRIER = [-300, 400]

const signed = (value: number, digits: number) => `${value < 0 ? '−' : '+'}${Math.abs(value).toFixed(digits)}`
const delayText = ({ delay, trusted }: Switch) => `${signed(delay, 3)} ms${trusted ? '' : ' ?'}`

interface LinesProps {
  marks: ReportMarks
  station?: StationMarks
  extent: Extent
  scale: Scale
  switches: boolean
  receiver: boolean
  /** Write the delays beside the lines. */
  labels?: boolean
}

/** Switches of GRAVES and marks of the receiver in a picture of one station. */
export function MarkLines({ marks, station, extent, scale, switches, receiver, labels }: LinesProps) {
  if (!station) return null
  const { x, y } = scale
  const [top, bottom] = [y(extent.high), y(extent.low)]
  const inside = (times: number[]) => times.filter((time) => time >= extent.begin && time <= extent.end)
  return (
    <>
      {switches &&
        switchLines(marks, station, extent.begin, extent.end).map(({ time, measured }, i) => {
          const at = x(time)
          const line = `M${at} ${top}V${y(CARRIER[1])}M${at} ${y(CARRIER[0])}V${bottom}`
          const kind = !measured ? 'grid' : measured.trusted ? 'switch' : 'switch weak'
          // The last label would not fit to the right of its line; every other one is lower, so that they do not meet
          const left = time > extent.begin + 0.75 * (extent.end - extent.begin)
          return (
            <g key={time} className={kind}>
              <path d={line} />
              {labels && measured && (
                <text x={at + (left ? -6 : 6)} y={top + (i % 2 ? 62 : 28)} textAnchor={left ? 'end' : 'start'}>
                  {delayText(measured)}
                  <tspan x={at + (left ? -6 : 6)} dy="15">
                    {formatLength(station, measured) ?? 'own clock'}
                  </tspan>
                </text>
              )}
            </g>
          )
        })}
      {receiver && (
        <g className="receiver">
          {inside(station.pulses).map((time) => <path key={time} className="pulse" d={`M${x(time)} ${bottom}v-7`} />)}
          {inside(station.lost).map((time) => <path key={time} className="lost" d={`M${x(time)} ${top + 11}l-5 -9h10z`} />)}
          {inside(station.marks).map((time) => <path key={time} className="gps" d={`M${x(time)} ${top + 1}l5 6l-5 6l-5 -6z`} />)}
        </g>
      )}
    </>
  )
}

function Key({ marks }: { marks: ReportMarks }) {
  const any = (values: (station: StationMarks) => unknown[]) => marks.stations.some((station) => values(station).length > 0)
  const sign = (kind: string, d: string, text: string) => (
    <span>
      <svg width="16" height="16" aria-hidden="true" className="marks-sign">
        <g className={kind}>
          <path d={d} className={kind} />
        </g>
      </svg>{' '}
      {text}
    </span>
  )
  return (
    <p className="muted key marks-key">
      {any((s) => s.switches.filter((other) => other.trusted)) && sign('switch', 'M8 0V16', 'Switch, measured')}
      {any((s) => s.switches.filter((other) => !other.trusted)) && sign('switch weak', 'M8 0V16', 'Switch, uncertain (?)')}
      {sign('grid', 'M8 0V16', `Every ${marks.period} s UTC, not measured`)}
      {any((s) => s.lost) && sign('lost', 'M8 13l-5 -9h10z', 'Receiver lost a sample')}
      {any((s) => s.marks) && sign('gps', 'M8 2l5 6l-5 6l-5 -6z', 'GPS mark, every 10 s')}
      {any((s) => s.pulses) && sign('pulse', 'M8 5v7', 'Short interference at one station')}
    </p>
  )
}

/** Delays of the switches at all stations on one scale, with their mutual shifts. */
function Shifts({ marks, zero, colors, expected }: {
  marks: ReportMarks
  zero: string
  colors: Record<string, string>
  /** Lengths of the signal path by the cameras in km, by event. */
  expected: Map<number, number>
}) {
  const { reference, shifts: found } = shifts(marks)
  const others = marks.stations.filter((station) => !found.some((shift) => shift.station === station))
  if (!reference) {
    return (
      <p>
        No switch could be measured at a station with GPS time. It shows only as a jump in an echo that is strong enough at that
        moment.
      </p>
    )
  }
  const all = found.flatMap(({ station }) => station.switches.map((other) => other.delay))
  const margin = Math.max(0.05, (Math.max(...all) - Math.min(...all)) * 0.08)
  const [low, high] = [Math.min(...all) - margin, Math.max(...all) + margin]
  const percent = (delay: number) => `${((delay - low) / (high - low)) * 100}%`
  const grids = [...new Set(marks.stations.flatMap((station) => station.switches.map((other) => other.grid)))].sort((a, b) => a - b)
  const clock = (grid: number) => new Date(Math.round((Date.parse(zero) + grid * 1000) / 100) * 100).toISOString().slice(11, 21)
  return (
    <>
      <ul className="shifts">
        {found.map(({ station, shift, error }) => (
          <li key={station.event}>
            <span>{station.name}</span>
            <span className="numeric">
              {station === reference
                ? 'compared with this one'
                : shift === null
                  ? 'no common switch'
                  : `${signed(shift, 3)} ± ${error.toFixed(3)} ms, path ${signed(shift * KM_PER_MS, 0)} km`}
            </span>
            <span className="track" aria-hidden="true">
              {station.switches.map((other) => (
                <span
                  key={other.grid}
                  className={other.trusted ? 'delay' : 'delay weak'}
                  style={{ left: percent(other.delay), background: colors[station.station] ?? OTHER_COLOR }}
                />
              ))}
            </span>
          </li>
        ))}
      </ul>
      <p className="muted scale-ends numeric">
        <span>{low.toFixed(2)} ms</span> <span>delay after the switch</span> <span>{high.toFixed(2)} ms</span>
      </p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Delays of the switches">
        <table>
          <thead>
            <tr>
              <th>Station</th>
              {expected.size > 0 && <th>Path by GMN</th>}
              {grids.map((grid) => (
                <th key={grid}>{clock(grid)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...found.map(({ station }) => station), ...others].map((station) => (
              <tr key={station.event}>
                <td>
                  {station.name}
                  {!station.gps && ', not GPS'}
                </td>
                {expected.size > 0 && <td>{expected.get(station.event)?.toFixed(0).concat(' km') ?? '—'}</td>}
                {grids.map((grid) => {
                  const other = station.switches.find((one) => one.grid === grid)
                  const length = other && pathLength(station, other)
                  const byCameras = expected.get(station.event)
                  return (
                    <td key={grid}>
                      {other ? delayText(other) : '—'}
                      {length && <div>{formatLength(station, other)}</div>}
                      {length && byCameras !== undefined && (
                        <div className="muted">{signed(Math.round(length.km - byCameras), 0)} km from GMN</div>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

interface Props {
  report: MeteorReport
  marks: ReportMarks
  match?: GmnMatch
  folder: string
  version: string
  colors: Record<string, string>
}

/** When the switches of the GRAVES beam arrived at the stations, with pictures of all recordings under each other. */
export default function Marks({ report, marks, match, folder, version, colors }: Props) {
  const [zoom, setZoom] = useState(WHOLE)
  const [receiver, setReceiver] = useState(true)
  const shown = marks.stations.filter((station) => station.picture !== null)
  if (!shown.length) return null
  const extent: Extent = {
    begin: Math.min(...shown.map(({ picture }) => picture!.begin)),
    end: Math.max(...shown.map(({ picture }) => picture!.end)),
    low: shown[0].picture!.low,
    high: shown[0].picture!.high,
  }
  const expected = new Map(
    (match?.recordings ?? []).flatMap((one) => (one.signal_path == null ? [] : [[one.event, one.signal_path] as [number, number]])),
  )
  const late = marks.stations.filter((station) => station.late !== null)
  const loose = marks.stations.filter((station) => !station.gps && station.late === null)
  return (
    <section className="marks" aria-label="Switches of the GRAVES beam">
      <h3>Switches of the GRAVES beam</h3>
      <p className="muted">
        GRAVES turns its beam every {marks.period} s of UTC and the echo jumps at that moment. The jump arrives later by the time
        the signal flies from GRAVES to the meteor and to the station, so it gives the length of this path, not of the path of the
        meteor.
        {late.map((station) => ` The clock of ${station.name} was ${Math.abs(station.late!).toFixed(1)} ms ${station.late! < 0 ? 'early' : 'late'}.`)}
        {loose.length > 0 &&
          ` Without GPS time, so not comparable here: ${loose.map((station) => station.name).join(', ')}.`}
      </p>
      <Shifts marks={marks} zero={report.zero} colors={colors} expected={expected} />
      <p className="muted">
        The path goes from GRAVES to the reflection point and to the station. By radio it is the delay without {LAG} ms, by which
        GRAVES switches after the whole {marks.period} s. That value was found by comparing with GMN paths of August 2026
        {expected.size > 0 && ', so the average difference from GMN is partly zero by construction'}; the radio alone gives 0.075 ms,
        which makes every path 9 km shorter.
      </p>
      <div className="layers">
        <button type="button" aria-pressed={receiver} onClick={() => setReceiver(!receiver)}>
          Marks of the receivers
        </button>
        {zoom !== WHOLE && (
          <button type="button" onClick={() => setZoom(WHOLE)}>
            Whole recordings
          </button>
        )}
      </div>
      <Key marks={marks} />
      {shown.map((station) => (
        <figure key={station.event}>
          <figcaption>
            <span className="station-dot" style={{ background: colors[station.station] }} aria-hidden="true" /> {station.name}
            {!station.gps && ', not GPS time'}
          </figcaption>
          <DopplerPlot
            label={`Whole recording, ${station.name}`}
            extent={extent}
            covered={station.picture!}
            decibels={station.picture!.decibels}
            picture={`${folder}${station.picture!.file}${version}`}
            height={190}
            zoom={zoom}
            onZoom={setZoom}
          >
            {(scale) => (
              <MarkLines
                marks={marks}
                station={station}
                extent={{ ...extent, begin: station.picture!.begin, end: station.picture!.end }}
                scale={scale}
                switches
                receiver={receiver}
                labels
              />
            )}
          </DopplerPlot>
        </figure>
      ))}
    </section>
  )
}
