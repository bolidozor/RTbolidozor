import { useEffect, useRef } from 'react'
import { Link } from 'react-router'
import {
  fitsUrl,
  previewUrl,
  snapshotsUrl,
  type DataFile,
  type MeteorEvent,
  type StationSnapshots,
} from '../lib/api'
import { formatDate, formatDateTime, formatPreciseClock, toSeconds } from '../lib/time'
import { eventTime, timeSource } from '../lib/timeline'
import { useJson } from '../lib/useJson'
import Js9Image from './Js9Image'
import MetadataList from './MetadataList'
import { Icon } from './ui'

export type Viewer = 'htfits' | 'js9'

function Preview({ file, viewer, alt }: { file: DataFile; viewer: Viewer; alt: string }) {
  if (viewer === 'js9') return <Js9Image url={fitsUrl(file)} />
  return <img src={previewUrl(file)} alt={alt} className="recording" />
}

function number(value: number | null, digits: number, unit = ''): string {
  return value === null ? '—' : value.toFixed(digits) + unit
}

interface Props {
  event: MeteorEvent
  viewer: Viewer
  onClose: () => void
  onPrevious?: () => void
  onNext?: () => void
}

export default function EventDetail({ event, viewer, onClose, onPrevious, onNext }: Props) {
  const { station, met_file: met, raw_file: raw } = event
  const time = eventTime(event)
  const snapshots = useJson<StationSnapshots[]>(snapshotsUrl(time))
  const snapshot = snapshots.data?.find((s) => s.station_info.identifier === station.identifier)?.snapshots[0]

  // On a small screen the detail opens below what the visitor sees.
  const card = useRef<HTMLElement>(null)
  useEffect(() => {
    card.current?.scrollIntoView({ block: 'nearest' })
  }, [])

  const corrected = event.corrected_start_time
  const facts = [
    ['Observed start', formatDateTime(event.obs_start_time)],
    ...(corrected
      ? [
          ['Corrected start', `${formatDate(corrected)} ${formatPreciseClock(corrected)} UTC`],
          ['Time from', timeSource(event)],
        ]
      : []),
    ['Duration', number(event.duration, 3, ' s')],
    ['Peak frequency', number(event.peak_frequency, 1, ' Hz')],
    ['Magnitude', number(event.magnitude, 3)],
    ['ID', met ? met.name.replace(/_met\.fits$/, '') : String(event.id)],
  ]

  return (
    <article className="card detail" ref={card}>
      <header>
        <div>
          <h2>{station.name}</h2>
          <p className="muted">{station.identifier}</p>
        </div>
        <div className="actions">
          <button type="button" className="button" aria-label="Previous event" disabled={!onPrevious} onClick={onPrevious}>
            <Icon name="left" />
          </button>
          <button type="button" className="button" aria-label="Next event" disabled={!onNext} onClick={onNext}>
            <Icon name="right" />
          </button>
          <button type="button" className="button" aria-label="Close detail" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
      </header>

      <figure>
        {met && <Preview file={met} viewer={viewer} alt="Event preview" />}
        <figcaption>Meteor</figcaption>
      </figure>
      <figure>
        {snapshot?.snap_file ? (
          <Preview file={snapshot.snap_file} viewer={viewer} alt="Snapshot" />
        ) : (
          <div className="recording empty">{snapshots.loading ? 'Loading…' : 'No snapshot'}</div>
        )}
        <figcaption>Whole minute around it</figcaption>
      </figure>

      <div className="facts">
        <dl>
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <MetadataList metadata={event.metadata} />
        <div className="actions">
          {met && (
            <a href={met.link} className="button">
              MET file
            </a>
          )}
          {raw && (
            <a href={raw.link} className="button">
              RAW file
            </a>
          )}
          <Link to={`/snapView?time=${toSeconds(time)}`} className="button">
            Snapshots
          </Link>
        </div>
      </div>
    </article>
  )
}
