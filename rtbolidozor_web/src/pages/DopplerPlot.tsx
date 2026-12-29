import { useEffect, useId, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { ticks, type Extent } from '../lib/report'
import { channelTable, grayToScale, type Decibels } from '../lib/viridis'

export type Zoom = [begin: number, end: number]
export interface Scale {
  x: (seconds: number) => number
  y: (hertz: number) => number
}

const LEFT = 44
const BOTTOM = 34
const TOP = 8
const RIGHT = 8
const SMALLEST_ZOOM = 0.02

export function path(points: [number, number][], { x, y }: Scale): string {
  return points.map(([t, f], i) => `${i ? 'L' : 'M'}${x(t).toFixed(1)} ${y(f).toFixed(1)}`).join('')
}

interface Props {
  label: string
  /** The whole range. */
  extent: Extent
  /** The part of the range that the picture covers, when it is not all of it. */
  covered?: { begin: number; end: number }
  picture?: string
  /** Loudness of black and white in the picture. */
  decibels?: Decibels
  height: number
  /** The visible part, as fractions of the whole range. */
  zoom: Zoom
  onZoom: (zoom: Zoom) => void
  children: (scale: Scale) => ReactNode
}

/** Doppler shift against time. Dragging sideways zooms, pointing reads the values. */
export default function DopplerPlot({ label, extent, covered = extent, picture, decibels, height, zoom, onZoom, children }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const clip = useId()
  const colors = useId()
  const [width, setWidth] = useState(320)
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null)
  const [drag, setDrag] = useState<number | null>(null)

  useEffect(() => {
    if (!box.current || !('ResizeObserver' in window)) return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(200, entry.contentRect.width)))
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])

  const length = extent.end - extent.begin
  const begin = extent.begin + zoom[0] * length
  const end = extent.begin + zoom[1] * length
  const right = width - RIGHT
  const bottom = height - BOTTOM
  const scale: Scale = {
    x: (t) => LEFT + ((t - begin) / (end - begin)) * (right - LEFT),
    y: (f) => TOP + ((extent.high - f) / (extent.high - extent.low)) * (bottom - TOP),
  }
  const place = (event: PointerEvent<SVGSVGElement>) => {
    const at = event.currentTarget.getBoundingClientRect()
    return {
      x: Math.min(right, Math.max(LEFT, event.clientX - at.left)),
      y: Math.min(bottom, Math.max(TOP, event.clientY - at.top)),
    }
  }
  const fraction = (x: number) => zoom[0] + ((x - LEFT) / (right - LEFT)) * (zoom[1] - zoom[0])
  const finish = (event: PointerEvent<SVGSVGElement>) => {
    if (drag === null) return
    const [from, to] = [fraction(drag), fraction(place(event).x)].sort((a, b) => a - b)
    setDrag(null)
    if (to - from > SMALLEST_ZOOM * (zoom[1] - zoom[0]) && to - from > SMALLEST_ZOOM / 2) onZoom([from, to])
  }
  const times = ticks(begin, end, Math.max(2, Math.floor((right - LEFT) / 55)))
  const shifts = ticks(extent.low, extent.high, 5)
  const shown = pointer && {
    time: begin + ((pointer.x - LEFT) / (right - LEFT)) * (end - begin),
    shift: extent.high - ((pointer.y - TOP) / (bottom - TOP)) * (extent.high - extent.low),
  }

  return (
    <div ref={box} className="doppler-plot">
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={label}
        onPointerMove={(e) => setPointer(place(e))}
        onPointerLeave={() => setPointer(null)}
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.currentTarget.setPointerCapture(e.pointerId)
          setDrag(place(e).x)
        }}
        onPointerUp={finish}
        onPointerCancel={() => setDrag(null)}
        onDoubleClick={() => onZoom([0, 1])}
      >
        <clipPath id={clip}>
          <rect x={LEFT} y={TOP} width={right - LEFT} height={bottom - TOP} />
        </clipPath>
        <rect x={LEFT} y={TOP} width={right - LEFT} height={bottom - TOP} className="plot-ground" />
        {picture && (
          <filter id={colors} x="0" y="0" width="1" height="1" colorInterpolationFilters="sRGB">
            <feComponentTransfer>
              <feFuncR type="linear" {...grayToScale(decibels)} />
              <feFuncG type="linear" {...grayToScale(decibels)} />
              <feFuncB type="linear" {...grayToScale(decibels)} />
            </feComponentTransfer>
            <feComponentTransfer>
              <feFuncR type="table" tableValues={channelTable(0)} />
              <feFuncG type="table" tableValues={channelTable(1)} />
              <feFuncB type="table" tableValues={channelTable(2)} />
            </feComponentTransfer>
          </filter>
        )}
        <g clipPath={`url(#${clip})`}>
          {picture && (
            <image
              href={picture}
              x={scale.x(covered.begin)}
              y={TOP}
              width={scale.x(covered.end) - scale.x(covered.begin)}
              height={bottom - TOP}
              preserveAspectRatio="none"
              filter={`url(#${colors})`}
            />
          )}
          <line x1={LEFT} x2={right} y1={scale.y(0)} y2={scale.y(0)} className="zero" />
          <g className={picture && 'over-picture'}>{children(scale)}</g>
          {drag !== null && pointer && (
            <rect x={Math.min(drag, pointer.x)} y={TOP} width={Math.abs(pointer.x - drag)} height={bottom - TOP} className="selection" />
          )}
          {pointer && <path d={`M${pointer.x} ${TOP}V${bottom}M${LEFT} ${pointer.y}H${right}`} className="cross" />}
        </g>
        {times.map((t, i) => (
          <text key={t} x={scale.x(t)} y={bottom + 16} textAnchor="middle">
            {Number(t.toFixed(3))}
            {i === times.length - 1 && ' s'}
          </text>
        ))}
        {shifts.map((f, i) => (
          <text key={f} x={LEFT - 6} y={scale.y(f) + 4} textAnchor="end">
            {f / 1000}
            {i === shifts.length - 1 && ' kHz'}
          </text>
        ))}
        {shown && (
          <text x={LEFT} y={height - 3} className="reading">
            {`${shown.time.toFixed(4)} s, ${Math.round(shown.shift)} Hz`}
          </text>
        )}
      </svg>
    </div>
  )
}
