import { latLngBounds } from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useMemo, useState } from 'react'
import { CircleMarker, MapContainer, Polyline, TileLayer, Tooltip } from 'react-leaflet'
import type { GmnMatch } from '../lib/api'
import { extent, GRAVES, OTHER_COLOR, placeAt, type Site } from '../lib/meteor'
import './Leaflet.css'

const PATH = '#fddc9a'
// Labels of neighbors point different ways, so that they cover each other less
const DIRECTIONS = ['top', 'right', 'bottom', 'left'] as const

interface Props {
  sites: Site[]
  colors: Record<string, string>
  match?: GmnMatch
}

/** Stations that heard the meteor, the transmitter and, when cameras saw the meteor, its path and reflections. */
export default function MeteorMap({ sites, colors, match }: Props) {
  // On a phone the labels would cover the stations; there they open by a tap, and the charts explain the colors
  const [wide] = useState(() => window.innerWidth >= 700)
  const path = match?.trajectory
  const [start, end] = path ? extent(path) : [0, 0]
  const places = useMemo(
    () => [GRAVES, ...sites.map((site) => site.place), ...(path ? [placeAt(path, start), placeAt(path, end)] : [])],
    [sites, path, start, end],
  )
  const siteOf = (station: string) => sites.find((site) => site.stations.includes(station))?.place

  return (
    <section className="meteor-map" aria-label="Map of the meteor and the stations">
      <MapContainer
        bounds={latLngBounds(places)}
        boundsOptions={{ padding: wide ? [64, 36] : [36, 36] }}
        zoomSnap={0.25}
        scrollWheelZoom={false}
      >
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        />
        {path &&
          match.recordings.map((recording) => {
            const station = siteOf(recording.station)
            const reflection = placeAt(path, recording.distance)
            return (
              <Polyline
                key={recording.event}
                positions={station ? [GRAVES, reflection, station] : [GRAVES, reflection]}
                pathOptions={{ color: colors[recording.station] ?? OTHER_COLOR, weight: 2, opacity: 0.8 }}
              />
            )
          })}
        {path && (
          <>
            <Polyline
              positions={[placeAt(path, start), placeAt(path, end)]}
              pathOptions={{ color: PATH, weight: 3, dashArray: '2 7' }}
            />
            <Polyline positions={[placeAt(path, 0), placeAt(path, path.length)]} pathOptions={{ color: PATH, weight: 6 }}>
              <Tooltip>Path seen by cameras</Tooltip>
            </Polyline>
          </>
        )}
        <CircleMarker center={GRAVES} radius={7} pathOptions={{ color: '#0e0a16', weight: 2, fillColor: '#f6f1fa', fillOpacity: 1 }}>
          <Tooltip permanent direction="bottom">
            GRAVES
          </Tooltip>
        </CircleMarker>
        {sites.map(({ place, stations }, i) => (
          <CircleMarker
            key={stations[0]}
            center={place}
            radius={8}
            pathOptions={{ color: '#0e0a16', weight: 2, fillColor: colors[stations[0]] ?? OTHER_COLOR, fillOpacity: 1 }}
          >
            <Tooltip permanent={wide} direction={DIRECTIONS[i % DIRECTIONS.length]}>
              {stations.join(', ')}
            </Tooltip>
          </CircleMarker>
        ))}
      </MapContainer>
    </section>
  )
}
