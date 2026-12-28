import { CircleMarker, Polyline, Tooltip } from 'react-leaflet'
import type { GmnMatch } from '../lib/api'
import { extent, GRAVES, OTHER_COLOR, PATH_COLOR, placeAt, type Site } from '../lib/meteor'

export function Graves() {
  return (
    <CircleMarker center={GRAVES} radius={7} pathOptions={{ color: '#0e0a16', weight: 2, fillColor: '#f6f1fa', fillOpacity: 1 }}>
      <Tooltip permanent direction="bottom">
        GRAVES
      </Tooltip>
    </CircleMarker>
  )
}

interface Props {
  match: GmnMatch
  sites: Site[]
  colors: Record<string, string>
}

/** Path of a meteor with the parts that the cameras did not see, and the way of the signal to every station. */
export function MeteorLines({ match: { trajectory: path, recordings }, sites, colors }: Props) {
  const [start, end] = extent(path)
  return (
    <>
      {recordings.map(({ event, station, distance }) => {
        const site = sites.find(({ stations }) => stations.includes(station))
        const reflection = placeAt(path, distance)
        return (
          <Polyline
            key={event}
            interactive={false}
            positions={site ? [GRAVES, reflection, site.place] : [GRAVES, reflection]}
            pathOptions={{ color: colors[station] ?? OTHER_COLOR, weight: 2, opacity: 0.8 }}
          />
        )
      })}
      <Polyline
        interactive={false}
        positions={[placeAt(path, start), placeAt(path, end)]}
        pathOptions={{ color: PATH_COLOR, weight: 3, dashArray: '2 7' }}
      />
      <Polyline
        interactive={false}
        positions={[placeAt(path, 0), placeAt(path, path.length)]}
        pathOptions={{ color: PATH_COLOR, weight: 6 }}
      />
    </>
  )
}
