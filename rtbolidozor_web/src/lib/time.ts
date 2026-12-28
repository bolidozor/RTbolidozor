// All times on the site are UTC. Form fields and addresses carry them without
// a zone ("2026-12-27T10:00"), so the zone is added here when they are read.

export const MINUTE = 60_000
export const HOUR = 60 * MINUTE

export function parseUtc(value: string | null | undefined): Date | null {
  if (!value) return null
  const time = new Date(/(Z|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`)
  return Number.isNaN(time.getTime()) ? null : time
}

/** "2026-12-27T10:00", the format of <input type="datetime-local">. */
export function toMinutes(time: Date): string {
  return time.toISOString().slice(0, 16)
}

/** "2026-12-27T10:00:30" */
export function toSeconds(time: Date): string {
  return time.toISOString().slice(0, 19)
}

export function formatDateTime(iso: string | null | undefined): string {
  const time = parseUtc(iso)
  return time ? `${toSeconds(time).replace('T', ' ')} UTC` : '—'
}

export function formatDate(iso: string): string {
  return parseUtc(iso)?.toISOString().slice(0, 10) ?? '—'
}

export function formatClock(iso: string): string {
  return parseUtc(iso)?.toISOString().slice(11, 19) ?? '—'
}

/** "10:15:03.123", for times known better than to a second. */
export function formatPreciseClock(iso: string): string {
  return parseUtc(iso)?.toISOString().slice(11, 23) ?? '—'
}

export function formatAge(iso: string, now = Date.now()): string {
  const hours = Math.floor((now - new Date(iso).getTime()) / HOUR)
  if (hours < 1) return 'just now'
  if (hours < 24) return `${hours}h ago`
  return `${Math.floor(hours / 24)}d ago`
}
