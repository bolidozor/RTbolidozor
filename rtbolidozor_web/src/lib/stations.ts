import type { Observatory } from './api'

export function isOnline(observatory: Observatory): boolean {
  return observatory.stations.some((station) => station.status === 'active')
}

/** Observatories with an active station first, each group from Z to A. */
export function sortObservatories(observatories: Observatory[]): Observatory[] {
  const online = (o: Observatory) => Number(isOnline(o))
  return [...observatories].sort(
    (a, b) => online(b) - online(a) || b.identifier.localeCompare(a.identifier),
  )
}

const statusClasses: Record<string, string> = {
  active: 'good',
  inactive: 'warning',
  offline: 'bad',
  error: 'bad',
  maintenance: 'planned',
  pending: 'planned',
  retired: 'gone',
  replaced: 'gone',
}

export function statusClass(status: string): string {
  return statusClasses[status] ?? ''
}

/** This month's RMOB chart, for example …/rmob/OBSUPICE-R6_122026.svg */
export function rmobUrl(station: string, now = new Date()): string {
  const [year, month] = now.toISOString().split('-')
  return `https://space.astro.cz/bolidozor/support/rmob/${station}_${month}${year}.svg`
}
