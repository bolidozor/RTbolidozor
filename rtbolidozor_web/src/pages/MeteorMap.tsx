import { latLngBounds } from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useMemo, useState } from 'react'
import { CircleMarker, MapContainer, Polyline, TileLayer, Tooltip, useMap, useMapEvents } from 'react-leaflet'
import type { GmnMatch } from '../lib/api'
import { placeLabels } from '../lib/labels'
import { extent, GRAVES, OTHER_COLOR, placeAt, type Site } from '../lib/meteor'
import './Leaflet.css'

const PATH = '#fddc9a'
const LETTER = 9
const LABEL_PADDING = 17

interface Props {
  sites: Site[]
  colors: Record<string, string>
  match?: GmnMatch
}

/** Station points; which side each label is on depends on the zoom, so that the labels don't cover each other. */
function Stations({ sites, colors, labeled }: { sites: Site[]; colors: Record<string, string>; labeled: boolean }) {
  const map = useMap()
  const [zoom, setZoom] = useState(() => map.getZoom())
  useMapEvents({ zoomend: () => setZoom(map.getZoom()) })
  const directions = useMemo(() => {
    const { min, max } = map.getPixelBounds()
    return placeLabels(
      sites.map(({ place, stations }) => {
        const { x, y } = map.project(place, zoom)
        return { x, y, width: stations.join(', ').length * LETTER + LABEL_PADDING }
      }),
      min && max ? [min.x, min.y, max.x, max.y] : [-Infinity, -Infinity, Infinity, Infinity],
    )
  }, [map, sites, zoom])
  return sites.map(({ place, stations }, i) => (
    <CircleMarker
      key={stations[0]}
      center={place}
      radius={8}
      pathOptions={{ color: '#0e0a16', weight: 2, fillColor: colors[stations[0]] ?? OTHER_COLOR, fillOpacity: 1 }}
    >
      <Tooltip key={directions[i]} permanent={labeled} direction={directions[i]}>
        {stations.join(', ')}
      </Tooltip>
    </CircleMarker>
  ))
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
        <Stations sites={sites} colors={colors} labeled={wide} />
      </MapContainer>
    </section>
  )
}
