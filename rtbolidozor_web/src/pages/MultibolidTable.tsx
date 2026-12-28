import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Link } from 'react-router'
import { previewUrl, type GmnMatch, type MeteorEvent, type MultiStationEvent } from '../lib/api'
import { groupCounts, multibolidLink } from '../lib/meteor'
import { hasGpsTime } from '../lib/timeline'
import { formatClock, formatDate, formatPreciseClock } from '../lib/time'
import './MultibolidTable.css'
import { GroupStatus } from './ui'

const POPUP = { width: 420, height: 360, gap: 8 }
// A pointer that only passes over the table should not load pictures
const HOVER_DELAY = 150

const GRADES: Record<GmnMatch['grade'], [label: string, status: string]> = {
  confirmed: ['confirmed', 'good'],
  probable: ['probable', 'warning'],
  candidate: ['uncertain', 'warning'],
}

interface Open {
  event: MeteorEvent
  style: CSSProperties
  /** Opened by a click or a tap, so it stays until the next one. */
  pinned: boolean
}

/** Next to the button, on the side with more room, and never outside the window. */
function beside(button: HTMLElement): CSSProperties {
  const { left, top, bottom } = button.getBoundingClientRect()
  const width = Math.min(POPUP.width, window.innerWidth - 2 * POPUP.gap)
  const below = window.innerHeight - bottom
  return {
    width,
    left: Math.max(POPUP.gap, Math.min(left, window.innerWidth - width - POPUP.gap)),
    maxHeight: Math.max(top, below) - 2 * POPUP.gap,
    ...(below >= POPUP.height || below >= top
      ? { top: bottom + POPUP.gap }
      : { bottom: window.innerHeight - top + POPUP.gap }),
  }
}

/** Which recording is shown in the popup. Only one at a time, and its picture is not loaded before. */
function usePopup() {
  const [open, setOpen] = useState<Open | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)

  useEffect(() => () => clearTimeout(timer.current), [])
  useEffect(() => {
    if (!open) return
    const close = () => setOpen(null)
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && close()
    const onPress = (event: PointerEvent) => !(event.target as Element).closest('[data-recording], .picture-popup') && close()
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onPress)
    // Also the sideways scrolling of the table, which does not bubble
    window.addEventListener('scroll', close, true)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onPress)
      window.removeEventListener('scroll', close, true)
    }
  }, [open])

  const triggers = (event: MeteorEvent) => ({
    'data-recording': event.id,
    'aria-expanded': open?.event.id === event.id,
    onPointerEnter: ({ pointerType, currentTarget }: React.PointerEvent<HTMLElement>) => {
      if (pointerType !== 'mouse') return
      clearTimeout(timer.current)
      timer.current = setTimeout(
        () => setOpen((now) => (now?.pinned ? now : { event, style: beside(currentTarget), pinned: false })),
        HOVER_DELAY,
      )
    },
    onPointerLeave: () => {
      clearTimeout(timer.current)
      setOpen((now) => (now?.pinned ? now : null))
    },
    onClick: ({ currentTarget }: React.MouseEvent<HTMLElement>) => {
      clearTimeout(timer.current)
      const style = beside(currentTarget)
      setOpen((now) => (now?.pinned && now.event.id === event.id ? null : { event, style, pinned: true }))
    },
  })
  return { open, triggers }
}

function Picture({ event, style }: Open) {
  const [failed, setFailed] = useState(false)
  const start = event.corrected_start_time
  return (
    <div className="picture-popup" style={style} role="group" aria-label={`Recording of ${event.station.name}`}>
      <p>
        <strong>{event.station.name}</strong>{' '}
        <span className="muted numeric">
          {start ? formatPreciseClock(start) : formatClock(event.obs_start_time)}
          {event.duration !== null && `, ${event.duration.toFixed(2)} s`}
        </span>
      </p>
      {event.met_file && !failed ? (
        <img
          src={previewUrl(event.met_file)}
          alt={`Detection by ${event.station.name}`}
          className="recording"
          onError={() => setFailed(true)}
        />
      ) : (
        <p className="muted">No picture</p>
      )}
    </div>
  )
}

const number = (value: number | null | undefined, digits: number) =>
  value === null || value === undefined ? '—' : value.toFixed(digits).replace('-', '−')

function Row({ group, triggers }: { group: MultiStationEvent; triggers: ReturnType<typeof usePopup>['triggers'] }) {
  const { events, rating, timestamp } = group
  const { stations, cameras, measured } = groupCounts(group)
  const match = group.gmn?.[0]
  const path = match?.trajectory
  const recordings = [...events].sort((a, b) => a.station.identifier.localeCompare(b.station.identifier))
  const lengths = events.map((event) => event.duration).filter((duration) => duration !== null)
  const [grade, status] = match ? GRADES[match.grade] : ['—', '']
  return (
    <tr>
      <th scope="row">
        <Link to={multibolidLink(group.id)}>
          {formatDate(timestamp)} {formatClock(timestamp)}
        </Link>{' '}
        <GroupStatus group={group} />
      </th>
      <td title={rating && `${rating.votes} votes, automatic ${rating.automatic.toFixed(1)}`}>{number(rating?.stars, 1)}</td>
      <td>{stations}</td>
      <td>{measured ?? '—'}</td>
      <td>
        {events.filter(hasGpsTime).length}
        {events.length > stations && <span className="muted"> of {events.length}</span>}
      </td>
      <td>{lengths.length ? Math.max(...lengths).toFixed(2) : '—'}</td>
      <td>{match ? <span className={`status ${status}`}>{grade}</span> : grade}</td>
      <td>{cameras ?? '—'}</td>
      <td>{path ? path.shower || 'sporadic' : '—'}</td>
      <td>{number(path?.initial_speed, 1)}</td>
      <td>{path ? `${path.begin_height.toFixed(0)}–${path.end_height.toFixed(0)}` : '—'}</td>
      <td>{number(path?.magnitude, 1)}</td>
      <td className="recorded">
        {recordings.map((event) => (
          <button key={event.id} type="button" {...triggers(event)}>
            {event.station.identifier}{' '}
            {event.duration !== null && <span className="muted">{event.duration.toFixed(1)} s</span>}
          </button>
        ))}
      </td>
    </tr>
  )
}

const COLUMNS: [label: string, meaning?: string][] = [
  ['Time (UTC)'],
  ['Stars', 'Rating from 0 to 5'],
  ['Stations'],
  ['Doppler', 'Stations where the Doppler shift of the head was measured; — when not processed yet'],
  ['GPS time', 'Recordings with time from GPS'],
  ['Longest [s]', 'The longest recording'],
  ['GMN match', 'How sure the match with the Global Meteor Network is'],
  ['Cameras', 'GMN cameras that saw the meteor'],
  ['Shower'],
  ['Speed [km/s]', 'From the cameras'],
  ['Height [km]', 'Start and end of the path seen by the cameras'],
  ['Magnitude', 'Absolute, from the cameras'],
  ['Recorded by'],
]

/** Multi-station events as plain data, one per row. The picture of a recording opens in a popup. */
export default function MultibolidTable({ groups }: { groups: MultiStationEvent[] }) {
  const { open, triggers } = usePopup()
  return (
    <>
      <p className="muted">Point at a station in the last column, or tap it, to see its recording.</p>
      <div className="event-table" tabIndex={0} role="region" aria-label="Table of multi-station events">
        <table className="numeric">
          <thead>
            <tr>
              {COLUMNS.map(([label, meaning]) => (
                <th key={label} scope="col" title={meaning}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <Row key={group.id} group={group} triggers={triggers} />
            ))}
          </tbody>
        </table>
      </div>
      {open && <Picture key={open.event.id} {...open} />}
    </>
  )
}
