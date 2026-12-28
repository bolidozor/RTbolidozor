import { lazy, Suspense, useEffect, useMemo } from 'react'
import { Link, Navigate, useParams } from 'react-router'
import { observatoriesUrl, previewUrl, type MeteorEvent, type MultiStationEvent, type Observatory, type Page } from '../lib/api'
import { formatError, multibolidLink, OTHER_COLOR, recordingBars, reflectionOf, sites, stationColors } from '../lib/meteor'
import { formatClock, formatDateTime, formatPreciseClock, parseUtc, toSeconds } from '../lib/time'
import { eventsLink, timeSource } from '../lib/timeline'
import { useJson } from '../lib/useJson'
import GroupCounts from './GroupCounts'
import MetadataList from './MetadataList'
import Stars from './Stars'
import './Multibolid.css'
import './MultibolidDetail.css'
import { GroupStatus, Icon, Notice, PageHead } from './ui'

const CameraPath = lazy(() => import('./CameraPath'))
const MeteorMap = lazy(() => import('./MeteorMap'))
const ExpectedHead = lazy(() => import('./HeadChart').then((module) => ({ default: module.ExpectedHead })))
const Report = lazy(() => import('./Report'))
const SideView = lazy(() => import('./SideView'))

type Colors = Record<string, string>

function Dot({ color }: { color?: string }) {
  return <span className="station-dot" style={{ background: color ?? OTHER_COLOR }} aria-hidden="true" />
}

/** When each station recorded, on one time scale. */
function Timing({ group, colors }: { group: MultiStationEvent; colors: Colors }) {
  const { bars, length } = recordingBars(group)
  const percent = (seconds: number) => `${(Math.max(0, seconds) / length) * 100}%`
  return (
    <section className="card timing">
      <h2>Recording times</h2>
      <ul>
        {bars.map(({ event, start, reflection }) => (
          <li key={event.id}>
            <span>{event.station.name}</span>
            <span className="track" aria-hidden="true">
              <span
                className="bar"
                style={{
                  left: percent(start),
                  width: percent(event.duration ?? 0),
                  background: colors[event.station.identifier],
                }}
              />
              {reflection !== null && <span className="reflection" style={{ left: percent(reflection) }} />}
            </span>
            <span className="numeric muted">+{start.toFixed(3)} s</span>
          </li>
        ))}
      </ul>
      <p className="muted">
        The whole scale is {length.toFixed(1)} s long, from the start of the first recording. A recording starts a moment
        before the echo, and not by the same time at every station.
        {bars.some((bar) => bar.reflection !== null) &&
          ' The light line marks when the reflection should come according to the cameras.'}
        {bars.some(({ event }) => !event.corrected_start_time) &&
          ' Times that are not corrected yet can be off by several seconds.'}
      </p>
    </section>
  )
}

function Recording({ event, group, color }: { event: MeteorEvent; group: MultiStationEvent; color?: string }) {
  const { station, met_file: met, raw_file: raw, corrected_start_time: corrected } = event
  const reflection = reflectionOf(event, group.gmn)
  const path = group.gmn?.find((match) => match.recordings.some((r) => r.event === event.id))?.trajectory
  const facts: [string, string][] = [
    ['Start (UTC)', corrected ? formatPreciseClock(corrected) : formatClock(event.obs_start_time)],
    ['Time from', timeSource(event) + (corrected && event.time_error !== null ? ` ${formatError(event.time_error)}` : '')],
    ['Length', event.duration === null ? '—' : `${event.duration.toFixed(3)} s`],
    ['Peak frequency', event.peak_frequency === null ? '—' : `${event.peak_frequency.toFixed(1)} Hz`],
    ['Signal magnitude', event.magnitude === null ? '—' : event.magnitude.toFixed(3)],
  ]
  if (reflection) {
    facts.push(['Reflection height', `${reflection.height.toFixed(1)} km`])
    if (reflection.speed_ratio !== null && path) {
      facts.push(['Speed from the echo', `${(reflection.speed_ratio * path.initial_speed).toFixed(1)} km/s`])
    }
  }

  return (
    <li className="card">
      <h3>
        <Dot color={color} /> {station.name}
      </h3>
      <p className="muted">
        {station.identifier}
        {station.location && `, ${station.location}`}
      </p>
      {met ? (
        <a href={previewUrl(met)} target="_blank" rel="noreferrer" title="Open the full picture">
          <img src={previewUrl(met)} alt={`Detection by ${station.name}`} className="recording" loading="lazy" />
        </a>
      ) : (
        <div className="recording empty">No preview</div>
      )}
      <dl>
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd className="numeric">{value}</dd>
          </div>
        ))}
      </dl>
      <MetadataList metadata={event.metadata} />
      <div className="actions">
        <Link to={eventsLink({ ...group, events: [event] })} className="button">
          Open in events
        </Link>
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
      </div>
    </li>
  )
}

function Detail({ group }: { group: MultiStationEvent }) {
  const { data: observatories, error } = useJson<Observatory[]>(observatoriesUrl)
  const { events, timestamp } = group
  const matches = group.gmn ?? []
  // The best match comes first, and the report is made with the same one
  const main = matches.length ? matches[0] : undefined
  const names = Object.fromEntries(events.map(({ station }) => [station.identifier, station.name]))
  const colors = useMemo(
    () =>
      stationColors([
        ...group.events.map((event) => event.station.identifier),
        ...(group.gmn ?? []).flatMap((match) => match.recordings.map((recording) => recording.station)),
      ]),
    [group],
  )
  const places = useMemo(() => sites(Object.keys(colors), observatories ?? []), [colors, observatories])
  const map = (match?: (typeof matches)[number]) =>
    observatories ? (
      <MeteorMap sites={places} colors={colors} match={match} />
    ) : (
      <Notice error={!!error}>{error ?? 'Loading…'}</Notice>
    )

  useEffect(() => {
    const before = document.title
    document.title = `Meteor ${formatDateTime(timestamp)} – RTbolidozor`
    return () => {
      document.title = before
    }
  }, [timestamp])

  return (
    <>
      <PageHead title={formatDateTime(timestamp)}>
        One meteor heard by several stations at the same moment. <GroupStatus group={group} />
      </PageHead>
      <Stars group={group} details />
      <GroupCounts group={group} />
      <div className="actions">
        <Link to={`/snapView?time=${toSeconds(parseUtc(timestamp)!)}`} className="button">
          Snapshots
        </Link>
        {events.length > 0 && (
          <Link to={eventsLink(group)} className="button">
            Open in events
          </Link>
        )}
        <a href={`/api/v1/multiStationEvent/?id=${group.id}`} className="button">
          Data (JSON)
        </a>
      </div>
      {group.status === 'cancelled' && (
        <Notice>After the time calibration, these recordings no longer belong together.</Notice>
      )}

      <Suspense fallback={<Notice>Loading…</Notice>}>
        {matches.map((match) => (
          <section key={match.trajectory.identifier} className="card path">
            <h2>Path of the meteor</h2>
            <div className="views">
              {map(match)}
              <SideView match={match} colors={colors} />
            </div>
            <CameraPath match={match} colors={colors} doppler={match !== main} />
          </section>
        ))}
        {!matches.length && (
          <section className="card path">
            <h2>Stations</h2>
            {map()}
            <p className="muted">
              No camera path belongs to this event, so it is not known where the meteor flew. The Global Meteor Network
              adds paths a few days late.
            </p>
          </section>
        )}
        {group.report ? (
          <Report url={group.report} colors={colors} names={names} match={main} />
        ) : (
          main && <ExpectedHead match={main} colors={colors} names={names} />
        )}
      </Suspense>

      {Object.keys(group.metadata ?? {}).length > 0 && (
        <section className="card">
          <MetadataList metadata={group.metadata} />
        </section>
      )}
      {events.length > 0 && (
        <>
          <Timing group={group} colors={colors} />
          <section>
            <h2>Recordings</h2>
            <ul className="stations">
              {events.map((event) => (
                <Recording key={event.id} event={event} group={group} color={colors[event.station.identifier]} />
              ))}
            </ul>
          </section>
        </>
      )}
    </>
  )
}

export default function MultibolidDetail() {
  const { id = '' } = useParams()
  const { data, loading, error } = useJson<Page<MultiStationEvent>>(
    `/api/v1/multiStationEvent/?${new URLSearchParams({ id })}`,
  )
  const group = loading ? undefined : data?.results[0]
  // The server answers with the event that this one was merged into
  if (group && group.id.toLowerCase() !== id.toLowerCase()) return <Navigate to={multibolidLink(group.id)} replace />

  return (
    <div className="page multibolid-view multibolid-detail">
      <Link to="/multibolid" className="back">
        <Icon name="left" /> All multi-station events
      </Link>
      {group ? (
        <Detail group={group} />
      ) : (
        <>
          <PageHead title="Multi-station event" />
          {loading && <Notice>Loading…</Notice>}
          {error && <Notice error>{error}</Notice>}
          {!loading && !error && <Notice>This event was not found.</Notice>}
        </>
      )}
    </div>
  )
}
