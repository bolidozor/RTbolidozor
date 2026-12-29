import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import type { GmnMatch } from '../lib/api'
import { formatLength, type ReportMarks } from '../lib/marks'
import { OTHER_COLOR, type Site } from '../lib/meteor'
import { type MeteorReport, reportFile } from '../lib/report'
import { mainRanges, ranges } from '../lib/space'
import { useJson } from '../lib/useJson'
import './Globe.css'
import { Notice } from './ui'

const Globe = lazy(() => import('./Globe'))

interface Props {
  sites: Site[]
  colors: Record<string, string>
  match?: GmnMatch
  /** Address of report.json, when there is a report. */
  report?: string | null
}

/** A globe with everything known about where the meteor was. Nothing without a camera path and measured lengths. */
export default function GlobeCard({ sites, colors, match, report: url = null }: Props) {
  const { data: report } = useJson<MeteorReport>(url)
  const { data: marks } = useJson<ReportMarks>(url && reportFile(url, 'marks.json'))
  const all = useMemo(() => ranges(url ? marks : null, sites), [url, marks, sites])
  const [chosen, setChosen] = useState<string[] | null>(null)
  const shown = useMemo(() => chosen ?? mainRanges(all), [chosen, all])
  const [near, setNear] = useState(false)
  const place = useRef<HTMLDivElement>(null)
  const known = Boolean(match || all.length)

  // The 3D library is large, so it waits until somebody scrolls here
  useEffect(() => {
    if (!known || !place.current || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(([entry]) => entry.isIntersecting && setNear(true), { rootMargin: '300px' })
    observer.observe(place.current)
    return () => observer.disconnect()
  }, [known])

  if (!known) return null
  const clock = (grid: number) =>
    report ? new Date(Math.round((Date.parse(report.zero) + grid * 1000) / 100) * 100).toISOString().slice(11, 21) : `${grid.toFixed(1)} s`
  const heard = (marks?.stations ?? []).filter(({ station }) => all.some((range) => range.station === station))
  const missing = (url ? (marks?.stations ?? []) : []).filter((station) => !heard.includes(station))
  const toggle = (id: string) => setChosen(shown.includes(id) ? shown.filter((one) => one !== id) : [...shown, id])

  return (
    <section className="card globe" aria-label="Globe">
      <h2>Globe</h2>
      <p className="muted">
        {match
          ? 'The thick line is the path seen by the cameras, dashed before and after it, where only the radio could hear the meteor. Thin lines are the signal from GRAVES over the reflection point to each station.'
          : 'No camera path belongs to this event, so only the measured distances are here.'}
      </p>
      <div ref={place} className="globe-place">
        {near ? (
          <Suspense fallback={<Notice>Loading the globe…</Notice>}>
            <Globe sites={sites} colors={colors} match={match} ranges={all} shown={shown} />
          </Suspense>
        ) : (
          <div className="globe-view" />
        )}
      </div>
      {all.length > 0 && (
        <>
          <h3>Ellipsoids of the measured distances</h3>
          <p className="muted">
            The signal flew from GRAVES over the meteor to the station this many kilometres, so the meteor was somewhere on the
            ellipsoid. Each station hears it from another place of the path, so they need not meet in one point. At first the most
            exact one of each station is shown.
          </p>
          <ul className="ranges">
            {heard.map((station) => {
              const byCameras = match?.recordings.find(({ event }) => event === station.event)?.signal_path
              return (
                <li key={station.event}>
                  <span>
                    <span className="station-dot" style={{ background: colors[station.station] ?? OTHER_COLOR }} aria-hidden="true" />{' '}
                    {station.name}
                    {byCameras != null && <span className="muted numeric"> GMN {byCameras.toFixed(0)} km</span>}
                  </span>
                  <span className="globe-buttons" role="group" aria-label={`Ellipsoids of ${station.name}`}>
                    {all
                      .filter((range) => range.id.startsWith(`${station.event} `))
                      .map(({ id, measured }) => (
                        <button key={id} type="button" className="numeric" aria-pressed={shown.includes(id)} onClick={() => toggle(id)}>
                          <span>{formatLength(station, measured)}</span> <small>{clock(measured.grid)}</small>
                        </button>
                      ))}
                  </span>
                </li>
              )
            })}
          </ul>
        </>
      )}
      {missing.length > 0 && (
        <p className="muted">Without a measured distance: {missing.map((station) => station.name).join(', ')}.</p>
      )}
    </section>
  )
}
