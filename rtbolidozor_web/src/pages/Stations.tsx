import { useEffect } from 'react'
import { Link, useLocation } from 'react-router'
import { observatoriesUrl, type Observatory } from '../lib/api'
import { isOnline, rmobUrl, sortObservatories, statusClass } from '../lib/stations'
import { useJson } from '../lib/useJson'
import MetadataList from './MetadataList'
import './Stations.css'
import { Icon, Notice, PageHead } from './ui'

function ObservatoryCard({ observatory }: { observatory: Observatory }) {
  return (
    <li className="card" id={observatory.name}>
      <div className="card-head">
        <div>
          <h3>{observatory.name}</h3>
          <p className="muted">
            {observatory.identifier}, {observatory.location}
          </p>
        </div>
        <a href={`#${encodeURIComponent(observatory.name)}`} aria-label={`Link to ${observatory.name}`}>
          <Icon name="link" />
        </a>
      </div>
      <MetadataList metadata={observatory.metadata} />
      <ul className="receivers">
        {[...observatory.stations].reverse().map(({ identifier, status, metadata }) => (
          <li key={identifier}>
            <strong>{identifier}</strong> <span className={`status ${statusClass(status)}`}>{status}</span>
            {status === 'active' && <Link to={`/clocks?station=${encodeURIComponent(identifier)}`}>Clocks</Link>}
            {status === 'active' && (
              <a href={rmobUrl(identifier)}>
                <img src={rmobUrl(identifier)} alt={`RMOB chart of ${identifier}`} loading="lazy" />
              </a>
            )}
            <MetadataList metadata={metadata} />
          </li>
        ))}
      </ul>
    </li>
  )
}

function Observatories({ title, list }: { title: string; list: Observatory[] }) {
  if (!list.length) return null
  return (
    <section>
      <h2>
        {title} <span className="muted">{list.length}</span>
      </h2>
      <ul className="observatories">
        {list.map((observatory) => (
          <ObservatoryCard key={observatory.identifier} observatory={observatory} />
        ))}
      </ul>
    </section>
  )
}

export default function Stations() {
  const { data, loading, error } = useJson<Observatory[]>(observatoriesUrl)
  const { hash } = useLocation()

  // The cards do not exist yet when the browser looks for the linked one.
  useEffect(() => {
    if (data && hash) document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView()
  }, [data, hash])

  const sorted = sortObservatories(data ?? [])
  return (
    <div className="page stations">
      <PageHead title="Stations">
        Observatories of the network and their receivers. Charts show this month’s activity by day and hour.{' '}
        <Link to="/clocks">Accuracy of the station clocks</Link>
      </PageHead>
      {loading && <Notice>Loading…</Notice>}
      {error && <Notice error>{error}</Notice>}
      {data?.length === 0 && <Notice>No stations found.</Notice>}
      <Observatories title="Online" list={sorted.filter(isOnline)} />
      <Observatories title="Offline" list={sorted.filter((observatory) => !isOnline(observatory))} />
    </div>
  )
}
