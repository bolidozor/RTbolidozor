import { useState } from 'react'
import { FIRST_DAY, isDay, shifted, today, withEnd, withStart, type Period } from '../lib/period'
import { Icon } from './ui'

/** A date that is reported only when complete: while a year is typed, the field passes through years like 0002. */
function DayField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const last = today()
  return (
    <input
      type="date"
      aria-label={label}
      min={FIRST_DAY}
      max={last}
      value={draft ?? value}
      onChange={({ target }) => {
        const complete = isDay(target.value, last)
        setDraft(complete ? null : target.value)
        if (complete) onChange(target.value)
      }}
      onBlur={() => setDraft(null)}
    />
  )
}

/** Chooses days, at most a month at once. */
export default function PeriodPicker({ period, onChange }: { period: Period; onChange: (period: Period) => void }) {
  return (
    <div className="period" role="group" aria-label="Period, at most a month">
      <button
        type="button"
        className="button"
        aria-label="Earlier"
        disabled={period.from <= FIRST_DAY}
        onClick={() => onChange(shifted(period, -1))}
      >
        <Icon name="left" />
      </button>
      <DayField label="From" value={period.from} onChange={(from) => onChange(withStart(period, from))} />
      <DayField label="To" value={period.to} onChange={(to) => onChange(withEnd(period, to))} />
      <button
        type="button"
        className="button"
        aria-label="Later"
        disabled={period.to >= today()}
        onClick={() => onChange(shifted(period, 1))}
      >
        <Icon name="right" />
      </button>
    </div>
  )
}
