import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import { eventsUrl, multiStationEventsUrl, type MeteorEvent, type MultiStationEvent, type Page } from '../lib/api'
import { formatDateTime, HOUR, parseUtc, toMinutes } from '../lib/time'
import { axisTicks, eventTime, parseWindow, position, timelineRows, type TimeWindow } from '../lib/timeline'
import { useJson } from '../lib/useJson'
import EventDetail, { type Viewer } from './EventDetail'
import './Events.css'
import { Icon, Notice, PageHead, Segmented } from './ui'

const WINDOW_SIZES: [hours: number, label: string][] = [
  [0.5, '30 min'],
  [1, '1 h'],
  [6, '6 h'],
]

/** One hour that ended two hours ago, so that stations have had time to upload it. */
function defaultWindow(): TimeWindow {
  const end = parseUtc(toMinutes(new Date(Date.now() - 2 * HOUR)))!
  return { start: new Date(end.getTime() - HOUR), end }
}

/** The From and To fields, which take effect with the Apply button. */
function WindowForm({ window, onApply }: { window: TimeWindow; onApply: (window: TimeWindow) => void }) {
  const [from, setFrom] = useState(toMinutes(window.start))
  const [to, setTo] = useState(toMinutes(window.end))
  const edited = parseWindow(from, to)

  const changeFrom = (value: string) => {
    setFrom(value)
    const start = parseUtc(value)
    // Keep the length of the window when the new start would be past its end.
    if (start && !parseWindow(value, to)) {
      setTo(toMinutes(new Date(start.getTime() + window.end.getTime() - window.start.getTime())))
    }
  }

  return (
    <form
      className="window-form"
      onSubmit={(e) => {
        e.preventDefault()
        if (edited) onApply(edited)
      }}
    >
      <label className="field">
        From (UTC)
        <input type="datetime-local" value={from} onChange={(e) => changeFrom(e.target.value)} />
      </label>
      <label className="field">
        To (UTC)
        <input type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      <button type="submit" className="button primary" disabled={!edited}>
        Apply
      </button>
    </form>
  )
}

interface TimelineProps {
  window: TimeWindow
  events: MeteorEvent[]
  multibolids: MultiStationEvent[]
  selected: string[]
  loading: boolean
  onToggle: (id: string) => void
}

function Timeline({ window, events, multibolids, selected, loading, onToggle }: TimelineProps) {
  const rows = useMemo(() => timelineRows(events, window), [events, window])
  return (
    <section className="card timeline" aria-label="Timeline" aria-busy={loading}>
      <div className="axis" aria-hidden="true">
        {axisTicks(window).map(({ pct, label }) => (
          <span key={pct} style={{ left: `${pct}%` }}>
            <span className="date">{label.slice(0, 5)} </span>
            {label.slice(6)}
          </span>
        ))}
      </div>
      {rows.map(({ station, dots }) => (
        <div key={station.identifier} className="row">
          <div className="name" title={station.identifier}>
            {station.name}
          </div>
          <div className="track">
            {multibolids.map((multibolid) => (
              <span
                key={multibolid.id}
                className="multibolid"
                style={{ left: `${position(new Date(multibolid.timestamp), window)}%` }}
              />
            ))}
            {dots.map(({ event, pct, size }) => {
              const time = formatDateTime(eventTime(event).toISOString())
              return (
                <button
                  key={event.id}
                  type="button"
                  className="dot"
                  style={{ left: `${pct}%`, width: size, height: size }}
                  title={time}
                  aria-label={`${station.name}, ${time}`}
                  aria-pressed={selected.includes(String(event.id))}
                  onClick={() => onToggle(String(event.id))}
                />
              )
            })}
          </div>
        </div>
      ))}
      <p className="key muted">
        Each dot is a detection, larger when it lasted longer. Vertical lines mark multi-station events.
      </p>
    </section>
  )
}

/** The address holds the window and the selected events, so every view can be shared. */
export default function Events() {
  const [params, setParams] = useSearchParams()
  const from = params.get('from')
  const to = params.get('to')
  const window = useMemo(() => parseWindow(from, to), [from, to])
  const selected = (params.get('selected') ?? '').split(',').filter(Boolean)

  const [multi, setMulti] = useState(selected.length > 1)
  const [viewer, setViewer] = useState<Viewer>('htfits')
  const [version, setVersion] = useState(0)

  const show = ({ start, end }: TimeWindow, ids: string[] = []) => {
    const next = new URLSearchParams({ from: toMinutes(start), to: toMinutes(end) })
    if (ids.length) next.set('selected', ids.join(','))
    setParams(next, { replace: true })
  }

  useEffect(() => {
    if (!window) {
      const { start, end } = defaultWindow()
      setParams({ from: toMinutes(start), to: toMinutes(end) }, { replace: true })
    }
  }, [window, setParams])

  const events = useJson<Page<MeteorEvent>>(window && eventsUrl(window.start, window.end), version)
  const multibolids = useJson<Page<MultiStationEvent>>(
    window && multiStationEventsUrl(window.start, window.end),
    version,
  )
  const loading = !window || events.loading || multibolids.loading
  const error = events.error ?? multibolids.error

  const inTime = useMemo(
    () => [...(events.data?.results ?? [])].sort((a, b) => eventTime(a).getTime() - eventTime(b).getTime()),
    [events.data],
  )

  if (!window) return null

  const hours = (window.end.getTime() - window.start.getTime()) / HOUR
  const shift = (direction: number) => {
    const by = (direction * hours * HOUR) / 2
    show({ start: new Date(window.start.getTime() + by), end: new Date(window.end.getTime() + by) })
  }
  const toggle = (id: string) => {
    if (selected.includes(id)) show(window, selected.filter((other) => other !== id))
    else show(window, multi ? [...selected, id] : [id])
  }
  const details = loading ? [] : selected.flatMap((id) => inTime.find((event) => String(event.id) === id) ?? [])
  const step = (event: MeteorEvent, by: number) => {
    const next = inTime[inTime.indexOf(event) + by]
    return next && !multi ? () => show(window, [String(next.id)]) : undefined
  }
  const stationCount = new Set(inTime.map((event) => event.station.identifier)).size
  const total = events.data?.count ?? 0

  return (
    <div className="page events-view">
      <PageHead title="Event browser">Pick a dot in the timeline to see the recording.</PageHead>

      <div className="controls">
        <WindowForm
          key={`${from} ${to}`}
          window={window}
          onApply={(edited) => {
            show(edited)
            setVersion(version + 1)
          }}
        />
        <div className="shift">
          <button type="button" className="button" onClick={() => shift(-1)} aria-label="Shift back">
            <Icon name="left" />
          </button>
          <Segmented
            label="Window"
            options={WINDOW_SIZES}
            value={hours}
            onChange={(size) => show({ start: window.start, end: new Date(window.start.getTime() + size * HOUR) })}
          />
          <button type="button" className="button" onClick={() => shift(1)} aria-label="Shift forward">
            <Icon name="right" />
          </button>
        </div>
        <div className="options">
        <Segmented
          label="Selection"
          options={[
            [false, 'Single'],
            [true, 'Multi'],
          ]}
          value={multi}
          onChange={(value) => {
            setMulti(value)
            show(window)
          }}
        />
        <Segmented<Viewer>
          label="Viewer"
          options={[
            ['htfits', 'Image'],
            ['js9', 'JS9'],
          ]}
          value={viewer}
          onChange={setViewer}
        />
        </div>
      </div>

      {error && <Notice error>{error}</Notice>}
      {!error && (
        <p className="muted" role="status">
          {loading
            ? 'Loading…'
            : inTime.length === 0
              ? 'No events in this window. Shift it or make it longer.'
              : `${total > inTime.length ? `First ${inTime.length} of ${total}` : inTime.length} events from ${stationCount} stations`}
        </p>
      )}
      {inTime.length > 0 && (
        <Timeline
          window={window}
          events={inTime}
          multibolids={multibolids.data?.results ?? []}
          selected={selected}
          loading={loading}
          onToggle={toggle}
        />
      )}
      {details.map((event) => (
        <EventDetail
          key={event.id}
          event={event}
          viewer={viewer}
          onClose={() => toggle(String(event.id))}
          onPrevious={step(event, -1)}
          onNext={step(event, 1)}
        />
      ))}
    </div>
  )
}
