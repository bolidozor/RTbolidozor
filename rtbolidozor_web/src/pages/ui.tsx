import type { ReactNode } from 'react'
import type { MultiStationEvent } from '../lib/api'

export function PageHead({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="page-head">
      <h1>{title}</h1>
      {children && <p>{children}</p>}
    </header>
  )
}

export function Notice({ error, children }: { error?: boolean; children: ReactNode }) {
  return (
    <div className={`notice ${error ? 'error' : ''}`} role={error ? 'alert' : 'status'}>
      {children}
    </div>
  )
}

/** Says when a multi-station event is not final. */
export function GroupStatus({ group: { status } }: { group: MultiStationEvent }) {
  if (status === 'cancelled') return <span className="status bad">cancelled</span>
  if (status !== 'preliminary') return null
  return (
    <span className="status warning" title="The times are not calibrated yet, stations may change">
      preliminary
    </span>
  )
}

interface SegmentedProps<T> {
  label: string
  options: [T, string][]
  value: T
  onChange: (value: T) => void
}

export function Segmented<T extends string | number | boolean>({
  label,
  options,
  value,
  onChange,
}: SegmentedProps<T>) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      <span>{label}</span>
      <div>
        {options.map(([option, text]) => (
          <button key={text} type="button" aria-pressed={option === value} onClick={() => onChange(option)}>
            {text}
          </button>
        ))}
      </div>
    </div>
  )
}

const ICONS = {
  map: 'M9 4 3 6.5v13L9 17l6 3 6-2.5v-13L15 7 9 4Zm0 0v13m6-10v13',
  events: 'M4 6h16M4 12h16M4 18h16M8 4v4m8 2v4m-5 2v4',
  multi: 'M12 3v7m0 0-7 9m7-9 7 9M5 19h14',
  stats: 'M5 20v-7m5 7V5m5 15V9m5 11v-4',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  left: 'm15 5-7 7 7 7',
  right: 'm9 5 7 7-7 7',
  close: 'm6 6 12 12M18 6 6 18',
  link: 'M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.7 5.7l1-1',
  sound: 'M4 10v4h4l5 4V6l-5 4H4Zm12-1a4 4 0 0 1 0 6m2.5-8.5a8 8 0 0 1 0 11',
  muted: 'M4 10v4h4l5 4V6l-5 4H4Zm12 0 5 5m0-5-5 5',
}

export function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={name === 'more' ? 3 : 1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={ICONS[name]} />
    </svg>
  )
}
