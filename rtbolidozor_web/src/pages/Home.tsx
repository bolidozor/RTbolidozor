import { Link } from 'react-router'
import { previewUrl, statsUrl, type MultiStationEvent, type Page, type Stats } from '../lib/api'
import { formatClock, formatDate } from '../lib/time'
import { useJson } from '../lib/useJson'
import './Home.css'
import Waterfall from './Waterfall'

const STEPS = [
  [
    'GRAVES transmits',
    'The space surveillance radar near Dijon, France, sends a continuous signal at 143.05 MHz.',
  ],
  ['A meteor reflects it', 'Air ionized by the meteor bounces the signal back to the ground, far beyond the horizon.'],
  ['Stations record the echo', 'Receivers across Central Europe store it as a FITS file and publish it within seconds.'],
  [
    'The network compares',
    'Echoes that several stations hear at the same moment are joined into one multi-station event.',
  ],
]

const PAGES = [
  ['/map', 'Live map', 'See which stations hear a meteor right now.'],
  ['/events', 'Event browser', 'Pick a time and open recordings, also in the JS9 viewer.'],
  ['/multibolid', 'Multi-station events', 'Compare one meteor as heard by several stations.'],
  ['/snapView', 'Snapshots', 'Look at the continuous signal of all stations side by side.'],
  ['/stations', 'Stations', 'Find an observatory and its monthly activity chart.'],
  ['/stats', 'Statistics', 'Follow activity by hour, day and season.'],
]

function Latest() {
  const { data } = useJson<Page<MultiStationEvent>>('/api/v1/multiStationEvent/?page_size=3')
  const groups = data?.results.filter((group) => group.events.some((event) => event.met_file)) ?? []
  if (!groups.length) return null
  return (
    <section className="band">
      <h2>Latest meteors heard by several stations</h2>
      <ul className="latest" tabIndex={0} aria-label="Latest events">
        {groups.map((group) => (
          <li key={group.id}>
            <Link to={`/multibolid?id=${group.id}`} className="card">
              <img
                className="recording"
                src={previewUrl(group.events.find((event) => event.met_file)!.met_file!)}
                alt=""
                loading="lazy"
              />
              <strong className="numeric">
                {formatDate(group.timestamp)} {formatClock(group.timestamp)} UTC
              </strong>
              <span className="muted">{group.events.length} stations</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function Home() {
  const { data: stats } = useJson<Stats>(statsUrl)
  const summary = stats?.summary

  return (
    <div className="home">
      <section className="intro">
        <div className="picture">
          <Waterfall />
          <span className="label head">head echo</span>
          <span className="label trail">fading trail</span>
        </div>
        <div className="text">
          <h1>Hear meteors by radio, as they fall</h1>
          <p>
            Bolidozor stations listen for echoes of the GRAVES radar, day and night and through clouds. Every
            detection ends up here.
          </p>
          <div className="actions">
            <Link to="/map" className="button primary">
              Open live map
            </Link>
            <Link to="/events" className="button">
              Browse events
            </Link>
          </div>
        </div>
      </section>

      {summary && (
        <dl className="figures">
          <div>
            <dt>detections</dt>
            <dd>{summary.total_events.toLocaleString('en')}</dd>
          </div>
          <div>
            <dt>multi-station events</dt>
            <dd>{summary.total_multibolid.toLocaleString('en')}</dd>
          </div>
          <div>
            <dt>stations heard this month</dt>
            <dd>{summary.active_stations_month}</dd>
          </div>
          {summary.date_from && (
            <div>
              <dt>first detection</dt>
              <dd>{summary.date_from.slice(0, 4)}</dd>
            </div>
          )}
        </dl>
      )}

      <Latest />

      <section className="band">
        <h2>How it works</h2>
        <ol className="steps">
          {STEPS.map(([title, text]) => (
            <li key={title}>
              <h3>{title}</h3>
              <p className="muted">{text}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="band">
        <h2>Explore the network</h2>
        <ul className="pages">
          {PAGES.map(([path, title, text]) => (
            <li key={path}>
              <Link to={path}>
                <h3>{title}</h3>
                <p className="muted">{text}</p>
              </Link>
            </li>
          ))}
        </ul>
      </section>

      <section className="fireball">
        <div>
          <h2>Did you see a fireball?</h2>
          <p>Your visual observation helps to work out where it flew.</p>
        </div>
        <a href="https://bolidozor.imo.net/" className="button" target="_blank" rel="noreferrer">
          Report it to IMO
        </a>
      </section>
    </div>
  )
}
