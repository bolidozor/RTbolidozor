import { type KeyboardEvent, useEffect, useId, useRef, useState } from 'react'
import type { GmnMatch } from '../lib/api'
import type { Site } from '../lib/meteor'
import type { Range } from '../lib/space'
import { createGlobe, type GlobeScene, type View } from './globeScene'
import { Notice } from './ui'

const VIEWS: [View, string][] = [
  ['overview', 'Overview'],
  ['above', 'From above'],
  ['meteor', 'Meteor'],
  ['earth', 'Whole Earth'],
]

interface Props {
  sites: Site[]
  colors: Record<string, string>
  match?: GmnMatch
  ranges: Range[]
  /** Ids of the ranges whose ellipsoids are drawn. */
  shown: string[]
}

/** The Earth with the meteor, the stations and the ellipsoids. It brings the 3D library, so load it only when needed. */
export default function Globe({ sites, colors, match, ranges, shown }: Props) {
  const container = useRef<HTMLDivElement>(null)
  const scene = useRef<GlobeScene | null>(null)
  const [failed, setFailed] = useState(false)
  const help = useId()

  useEffect(() => {
    try {
      scene.current = createGlobe(container.current!, { sites, colors, match, ranges })
    } catch {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- only the drawing itself shows whether WebGL works
      setFailed(true)
    }
    return () => {
      scene.current?.dispose()
      scene.current = null
    }
  }, [sites, colors, match, ranges])
  // After the scene, which has to exist by then
  useEffect(() => scene.current?.show(shown), [shown, sites, colors, match, ranges])

  function onKeyDown(event: KeyboardEvent) {
    const actions: Record<string, () => void> = {
      ArrowLeft: () => scene.current?.turn(-10, 0),
      ArrowRight: () => scene.current?.turn(10, 0),
      ArrowUp: () => scene.current?.turn(0, -5),
      ArrowDown: () => scene.current?.turn(0, 5),
      '+': () => scene.current?.zoom(0.8),
      '-': () => scene.current?.zoom(1.25),
    }
    if (!actions[event.key] || event.ctrlKey || event.metaKey) return
    event.preventDefault()
    actions[event.key]()
  }

  if (failed) return <Notice>This browser cannot draw in 3D. The map above and the lengths below show the same data.</Notice>
  return (
    <>
      <div
        ref={container}
        className="globe-view"
        role="group"
        aria-label="Globe with the meteor and the stations"
        aria-describedby={help}
        tabIndex={0}
        onKeyDown={onKeyDown}
      />
      <div className="globe-buttons" role="group" aria-label="View of the globe">
        {VIEWS.filter(([name]) => match || name !== 'meteor').map(([name, text]) => (
          <button key={name} type="button" onClick={() => scene.current?.view(name)}>
            {text}
          </button>
        ))}
        <button type="button" aria-label="Closer" onClick={() => scene.current?.zoom(0.7)}>
          +
        </button>
        <button type="button" aria-label="Further" onClick={() => scene.current?.zoom(1 / 0.7)}>
          −
        </button>
      </div>
      <p className="muted" id={help}>
        Turn it by dragging or with the arrow keys. On a phone drag sideways, or with two fingers in all directions.
      </p>
    </>
  )
}
