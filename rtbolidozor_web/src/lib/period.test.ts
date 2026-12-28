import { describe, expect, it } from 'vitest'
import { isDay, readPeriod, shifted, withEnd, withStart } from './period'

const LAST = '2026-12-28'

describe('period', () => {
  it('is the last month unless the address says otherwise', () => {
    expect(readPeriod(null, null, LAST)).toEqual({ from: '2026-11-28', to: LAST })
    expect(readPeriod('nonsense', '2027-05-01', LAST)).toEqual({ from: '2026-11-28', to: LAST })
    expect(readPeriod('2026-08-01', '2026-08-31', LAST)).toEqual({ from: '2026-08-01', to: '2026-08-31' })
    expect(readPeriod('2026-08-01', null, LAST)).toEqual({ from: '2026-08-01', to: '2026-08-31' })
    expect(readPeriod(null, '2026-01-31', LAST)).toEqual({ from: '2026-01-01', to: '2026-01-31' })
  })

  it('never gets longer than a month or turned around', () => {
    const august = { from: '2026-08-10', to: '2026-08-20' }
    expect(withStart(august, '2026-01-01')).toEqual({ from: '2026-01-01', to: '2026-01-31' })
    expect(withStart(august, '2026-09-01')).toEqual({ from: '2026-09-01', to: '2026-09-01' })
    expect(withStart(august, '2026-08-12')).toEqual({ from: '2026-08-12', to: '2026-08-20' })
    expect(withEnd(august, '2026-10-31')).toEqual({ from: '2026-10-01', to: '2026-10-31' })
    expect(withEnd(august, '2026-08-01')).toEqual({ from: '2026-08-01', to: '2026-08-01' })
  })

  it('moves by its own length and stops today', () => {
    expect(shifted({ from: '2026-08-10', to: '2026-08-16' }, -1, LAST)).toEqual({ from: '2026-08-03', to: '2026-08-09' })
    expect(shifted({ from: '2026-12-20', to: '2026-12-26' }, 1, LAST)).toEqual({ from: '2026-12-22', to: LAST })
  })

  it('refuses incomplete and impossible days', () => {
    for (const value of [null, '', '0002-08-01', '2026-13-01', '2026-12-29']) expect(isDay(value, LAST)).toBe(false)
  })
})
