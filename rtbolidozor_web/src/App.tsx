import { lazy, Suspense, useEffect, useState } from 'react'
import { Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router'
import { trackPage } from './lib/analytics'
import { DISCORD } from './lib/links'
import About from './pages/About'
import Contact from './pages/Contact'
import Home from './pages/Home'
import NotFound from './pages/NotFound'
import { Icon } from './pages/ui'

const Clocks = lazy(() => import('./pages/Clocks'))
const Events = lazy(() => import('./pages/Events'))
const MapPage = lazy(() => import('./pages/Map'))
const Multibolid = lazy(() => import('./pages/Multibolid'))
const MultibolidDetail = lazy(() => import('./pages/MultibolidDetail'))
const Snap = lazy(() => import('./pages/Snap'))
const Stations = lazy(() => import('./pages/Stations'))
const StatsPage = lazy(() => import('./pages/Stats'))

const MAIN: [path: string, label: string][] = [
  ['/map', 'Map'],
  ['/events', 'Events'],
  ['/multibolid', 'Multi-station'],
  ['/snapView', 'Snapshots'],
  ['/stations', 'Stations'],
  ['/stats', 'Statistics'],
  ['/about', 'About'],
  ['/contact', 'Contact'],
]

const TABS = [
  { path: '/map', label: 'Map', icon: 'map' },
  { path: '/events', label: 'Events', icon: 'events' },
  { path: '/multibolid', label: 'Multi', icon: 'multi' },
  { path: '/stats', label: 'Stats', icon: 'stats' },
] as const

const FIREBALL_FORM = 'https://bolidozor.imo.net/'

function Header() {
  return (
    <header className="header">
      <Link to="/" className="brand">
        <img src="/logo.svg" width="28" height="28" alt="" />
        RTbolidozor
      </Link>
      <nav aria-label="Main">
        {MAIN.map(([path, label]) => (
          <NavLink key={path} to={path}>
            {label}
          </NavLink>
        ))}
        <a href={FIREBALL_FORM} className="button" target="_blank" rel="noreferrer">
          Report a fireball
        </a>
      </nav>
    </header>
  )
}

/** The menu of small screens: four pages at the bottom and the rest under More. */
function Tabs() {
  const [open, setOpen] = useState(false)
  const close = () => setOpen(false)
  const rest = MAIN.filter(([path]) => !TABS.some((tab) => tab.path === path))
  return (
    <nav aria-label="Mobile" onKeyDown={(e) => e.key === 'Escape' && close()}>
      {open && (
        <div className="more" id="more">
          {rest.map(([path, label]) => (
            <NavLink key={path} to={path} onClick={close}>
              {label}
            </NavLink>
          ))}
          <a href={FIREBALL_FORM} target="_blank" rel="noreferrer">
            Report a fireball
          </a>
        </div>
      )}
      <div className="tabs">
        {TABS.map(({ path, label, icon }) => (
          <NavLink key={path} to={path} onClick={close}>
            <Icon name={icon} />
            {label}
          </NavLink>
        ))}
        <button type="button" aria-expanded={open} aria-controls="more" onClick={() => setOpen(!open)}>
          <Icon name={open ? 'close' : 'more'} />
          More
        </button>
      </div>
    </nav>
  )
}

export default function App() {
  const { pathname } = useLocation()
  const path = pathname.toLowerCase().replace(/(.)\/$/, '$1')

  useEffect(() => {
    trackPage(path)
    window.scrollTo(0, 0)
  }, [path])

  return (
    <div id="app">
      <Header />
      <main>
        <Suspense fallback={<p className="page muted">Loading…</p>}>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/map" element={<MapPage />} />
            <Route path="/realtime" element={<Navigate to="/map" replace />} />
            <Route path="/multibolid" element={<Multibolid />} />
            <Route path="/multibolid/:id" element={<MultibolidDetail />} />
            <Route path="/events" element={<Events />} />
            <Route path="/stats" element={<StatsPage />} />
            <Route path="/snapView" element={<Snap />} />
            <Route path="/stations" element={<Stations />} />
            <Route path="/clocks" element={<Clocks />} />
            <Route path="/about" element={<About />} />
            <Route path="/contact" element={<Contact />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </Suspense>
      </main>
      {path !== '/map' && (
        <footer className="footer">
          <span>Bolidozor radio meteor network</span>
          <a href="https://bolidozor.cz">bolidozor.cz</a>
          <a href={DISCORD}>Discord</a>
          <a href="https://github.com/bolidozor">GitHub</a>
          <a href="/portal/account/">Station managers</a>
        </footer>
      )}
      <Tabs />
    </div>
  )
}
