import { divIcon } from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import { MapContainer, Marker, Popup, TileLayer } from 'react-leaflet'
import { Link, useSearchParams } from 'react-router'
import { getAllPages, gmnMatchesUrl, observatoriesUrl, type GmnMatch, type Observatory } from '../lib/api'
import { readPeriod, type Period } from '../lib/period'
import { playDetectionSound, subscribeToDetections } from '../lib/realtime'
import { statusClass } from '../lib/stations'
import { useJson } from '../lib/useJson'
import './Leaflet.css'
import './Map.css'
import { Graves } from './MeteorLines'
import PeriodPicker from './PeriodPicker'
import SelectedMeteor from './SelectedMeteor'
import Trajectories from './Trajectories'
import { Icon, Notice } from './ui'

const HIGHLIGHT_TIME = 3_000
// From GRAVES to the eastern stations, so that the whole way of a signal is in view
const VIEW: [[number, number], [number, number]] = [
  [46.9, 5],
  [51, 18.6],
]

// Older recordings have not been matched with cameras
const MATCHED_SINCE = '2026-06-01'

type Activity = 'inactive' | 'active' | 'event'

const ICONS = Object.fromEntries(
  (['inactive', 'active', 'event'] as const).map((activity) => [
    activity,
    divIcon({ className: '', iconSize: [44, 44], html: `<div class="marker ${activity}"></div>` }),
  ]),
) as Record<Activity, ReturnType<typeof divIcon>>

interface Heard {
  key: number
  time: Date
  station: string
}

/** What the network has detected since the page was opened. */
function useDetections(sound: boolean) {
  const [activity, setActivity] = useState<Record<string, Activity>>({})
  const [heard, setHeard] = useState<Heard[]>([])
  const [connected, setConnected] = useState(false)
  const soundOn = useRef(sound)

  useEffect(() => {
    soundOn.current = sound
  }, [sound])

  useEffect(() => {
    const timers = new Map<string, ReturnType<typeof setTimeout>>()
    let count = 0
    const unsubscribe = subscribeToDetections(({ observatory, station }) => {
      if (soundOn.current) playDetectionSound()
      const entry = { key: ++count, time: new Date(), station: station || observatory }
      setHeard((previous) => [entry, ...previous].slice(0, 5))
      setActivity((previous) => ({ ...previous, [observatory]: 'event' }))
      clearTimeout(timers.get(observatory))
      timers.set(
        observatory,
        setTimeout(
          () => setActivity((previous) => ({ ...previous, [observatory]: 'active' })),
          HIGHLIGHT_TIME,
        ),
      )
    }, setConnected)
    return () => {
      unsubscribe()
      timers.forEach(clearTimeout)
    }
  }, [])

  return { activity, heard, connected }
}

export default function MapPage() {
  const { data: observatories, error } = useJson<Observatory[]>(observatoriesUrl)
  const [sound, setSound] = useState(true)
  const { activity, heard, connected } = useDetections(sound)
  const [params, setParams] = useSearchParams()
  const period = readPeriod(params.get('from'), params.get('to'))
  const seen = useJson<GmnMatch[]>(gmnMatchesUrl(period.from, period.to), 0, getAllPages)
  const matches = seen.loading ? null : seen.data
  // In the address, so that the meteor is still selected after coming back from its page
  const selected = params.get('meteor')
  const select = useCallback(
    (identifier: string | null) =>
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous)
          if (identifier) next.set('meteor', identifier)
          else next.delete('meteor')
          return next
        },
        { replace: true },
      ),
    [setParams],
  )
  const meteor = matches?.find(({ trajectory }) => trajectory.identifier === selected)
  const small = window.innerWidth < 700
  const showPeriod = ({ from, to }: Period) => setParams({ from, to }, { replace: true })

  return (
    <div className="map-view">
      <h1 className="visually-hidden">Live map</h1>
      <aside className="live" aria-label="Live detections">
        <div className="live-head">
          <span className={`status ${connected ? 'good' : 'warning'}`}>{connected ? 'Live' : 'Connecting…'}</span>
          <button
            type="button"
            className="button"
            aria-label="Sound"
            aria-pressed={sound}
            title={sound ? 'Turn sound off' : 'Turn sound on'}
            onClick={() => setSound(!sound)}
          >
            <Icon name={sound ? 'sound' : 'muted'} />
          </button>
        </div>
        {error && <Notice error>{error}</Notice>}
        {heard.length === 0 ? (
          <p className="muted">Waiting for the next meteor. Its station will light up on the map.</p>
        ) : (
          <ol>
            {heard.map(({ key, time, station }) => (
              <li key={key}>
                <time>{time.toISOString().slice(11, 19)}</time> {station}
              </li>
            ))}
          </ol>
        )}
      </aside>
      <section className="seen" aria-label="Meteors seen by cameras">
        <PeriodPicker period={period} onChange={showPeriod} />
        {seen.error ? (
          <Notice error>{seen.error}</Notice>
        ) : meteor ? (
          <SelectedMeteor key={meteor.trajectory.identifier} match={meteor} onClose={() => select(null)} />
        ) : (
          <p role="status">
            {!matches ? (
              'Loading…'
            ) : matches.length === 0 ? (
              <>
                No meteors matched with cameras in these days.
                {period.to < MATCHED_SINCE && ' Recordings from before June 2026 have not been matched yet.'}
              </>
            ) : (
              <>
                <Link to="/multibolid?gmn=1">
                  {matches.length} {matches.length === 1 ? 'meteor' : 'meteors'}
                </Link>{' '}
                seen by cameras and heard by us: <i /> sure or probable, <i className="uncertain" /> uncertain
              </>
            )}
          </p>
        )}
        <p className="muted">
          Paths: <a href="https://globalmeteornetwork.org/data/">Global Meteor Network</a>,{' '}
          <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
        </p>
      </section>
      <MapContainer
        bounds={VIEW}
        // On a phone, above the panel with the period
        boundsOptions={small ? { paddingTopLeft: [24, 100], paddingBottomRight: [0, 200] } : undefined}
        zoomSnap={0.25}
      >
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        />
        <Graves />
        {matches && observatories && (
          <Trajectories matches={matches} observatories={observatories} selected={selected} onSelect={select} />
        )}
        {observatories?.map((observatory) => (
          <Marker
            key={observatory.identifier}
            position={[Number(observatory.latitude), Number(observatory.longitude)]}
            icon={ICONS[activity[observatory.identifier] ?? 'inactive']}
            title={observatory.name}
            alt={observatory.name}
          >
            <Popup>
              <h2>{observatory.name}</h2>
              <p className="muted">
                {observatory.identifier}, {observatory.location}
              </p>
              <ul>
                {observatory.stations.map((station) => (
                  <li key={station.identifier}>
                    {station.identifier}{' '}
                    <span className={`status ${statusClass(station.status)}`}>{station.status}</span>
                  </li>
                ))}
              </ul>
            </Popup>
          </Marker>
        ))}
      </MapContainer>
    </div>
  )
}
