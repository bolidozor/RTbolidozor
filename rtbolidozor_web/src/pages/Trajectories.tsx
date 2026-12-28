import { memo, useEffect, useMemo, useState } from 'react'
import { CircleMarker, Pane, Polyline, useMap, useMapEvents } from 'react-leaflet'
import type { GmnMatch, Observatory } from '../lib/api'
import { OTHER_COLOR, PATH_COLOR, placeAt, sites, stationColors } from '../lib/meteor'
import { MeteorLines } from './MeteorLines'

const PANE = 'trajectories'

interface TrackProps {
  match: GmnMatch
  onHover: (identifier: string | null) => void
  onSelect: (identifier: string | null) => void
}

/** The part of a path that the cameras saw, with a dot where the meteor ended. */
const Track = memo(function Track({ match, onHover, onSelect }: TrackProps) {
  const { trajectory, grade } = match
  const { identifier } = trajectory
  const color = grade === 'candidate' ? OTHER_COLOR : PATH_COLOR
  const positions = useMemo(() => [placeAt(trajectory, 0), placeAt(trajectory, trajectory.length)], [trajectory])
  const handlers = useMemo(
    () => ({
      mouseover: () => onHover(identifier),
      mouseout: () => onHover(null),
      click: () => onSelect(identifier),
    }),
    [identifier, onHover, onSelect],
  )
  return (
    <>
      <Polyline positions={positions} interactive={false} pathOptions={{ color, weight: 3 }} />
      <CircleMarker center={positions[1]} radius={4} interactive={false} pathOptions={{ stroke: false, fillColor: color, fillOpacity: 1 }} />
      {/* Wide and invisible, so that a finger can hit it */}
      <Polyline
        positions={positions}
        className="track-target"
        bubblingMouseEvents={false}
        pathOptions={{ weight: 20, opacity: 0 }}
        eventHandlers={handlers}
      />
    </>
  )
})

interface Props {
  matches: GmnMatch[]
  observatories: Observatory[]
  /** Identifier of a trajectory. */
  selected: string | null
  onSelect: (identifier: string | null) => void
}

/** Meteors seen by cameras. The one under the pointer or the selected one shows how our stations heard it. */
export default memo(function Trajectories({ matches, observatories, selected, onSelect }: Props) {
  const map = useMap()
  const [hovered, setHovered] = useState<string | null>(null)
  useMapEvents({ click: () => onSelect(null) })
  const find = (identifier: string | null) => matches.find(({ trajectory }) => trajectory.identifier === identifier)
  const active = find(hovered) ?? find(selected)
  const stations = active?.recordings.map(({ station }) => station) ?? []

  useEffect(() => {
    const pane = map.getPane(PANE)
    if (pane) pane.style.opacity = active ? '0.35' : ''
  }, [map, active])

  return (
    <>
      <Pane name={PANE} style={{ zIndex: 390 }}>
        {matches.map((match) => (
          <Track key={match.trajectory.identifier} match={match} onHover={setHovered} onSelect={onSelect} />
        ))}
      </Pane>
      {active && (
        <MeteorLines
          key={active.trajectory.identifier}
          match={active}
          sites={sites(stations, observatories)}
          colors={stationColors(stations)}
        />
      )}
    </>
  )
})
