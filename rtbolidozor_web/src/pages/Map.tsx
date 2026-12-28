import { divIcon } from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useEffect, useRef, useState } from 'react'
import { MapContainer, Marker, Popup, TileLayer } from 'react-leaflet'
import { observatoriesUrl, type Observatory } from '../lib/api'
import { playDetectionSound, subscribeToDetections } from '../lib/realtime'
import { statusClass } from '../lib/stations'
import { useJson } from '../lib/useJson'
import './Leaflet.css'
import './Map.css'
import { Icon, Notice } from './ui'

const HIGHLIGHT_TIME = 3_000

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
      <MapContainer center={[49.8, 15.5]} zoom={window.innerWidth < 700 ? 6 : 7}>
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        />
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
