import { describe, expect, it } from 'vitest'
import {
  classifyLanderEvent,
  eraForYear,
  parseDateToSortKey,
  type LanderRecord,
} from './useCosmicData'
import { getEventFrameState } from '../utils/eventAnimations'

function makeLander(overrides: Partial<LanderRecord>): LanderRecord {
  return {
    jcat: 'D00001',
    name: 'Test Probe',
    owner_code: 'NASA',
    owner_name: 'NASA',
    state: 'US',
    longitude: null,
    latitude: null,
    lander_type: 'L',
    lander_type_label: 'Lander',
    status: 'L',
    launch_date: '2014-01-01',
    land_date: '2014-11-12',
    off_date: null,
    duration_days: 1,
    landing_site: null,
    comment: null,
    ...overrides,
  }
}

describe('useCosmicData helpers', () => {
  it('parses YYYY, YYYY-MM, and YYYY-MM-DD dates into sortable keys', () => {
    expect(parseDateToSortKey('1969-07-20')).toEqual({
      date: '1969-07-20',
      year: 1969,
      sortKey: 19690720,
    })
    expect(parseDateToSortKey('1898')).toEqual({
      date: '1898',
      year: 1898,
      sortKey: 18980615,
    })
    expect(parseDateToSortKey('')).toBeNull()
  })

  it('assigns eras cleanly across spaceflight and pre-spaceflight history', () => {
    expect(eraForYear(2025)).toBe('2020s')
    expect(eraForYear(1969)).toBe('1960s')
    expect(eraForYear(1957)).toBe('1950s')
    expect(eraForYear(1898)).toBe('Pre-1950')
  })

  it('classifies Philae bounce, Deep Impact collision, Cassini plunge, Mars entry, and Luna landing', () => {
    expect(
      classifyLanderEvent(
        makeLander({ name: 'Philae', lander_type: 'LI', comment: 'Landed on comet 67P, bounced' }),
        '67p-churyumov-gerasimenko'
      )
    ).toEqual({ kind: 'landing', profile: 'comet-bounce' })

    expect(
      classifyLanderEvent(
        makeLander({ name: 'DI Impactor', lander_type: 'I', comment: 'Comet impact experiment' }),
        '9p-tempel-1'
      )
    ).toEqual({ kind: 'collision', profile: 'kinetic-impact' })

    expect(
      classifyLanderEvent(
        makeLander({ name: 'Cassini', lander_type: 'LO', comment: 'Saturn atmospheric entry' }),
        'saturn'
      )
    ).toEqual({ kind: 'collision', profile: 'atmo-plunge' })

    expect(
      classifyLanderEvent(makeLander({ name: 'Perseverance', lander_type: 'L' }), 'mars')
    ).toEqual({ kind: 'landing', profile: 'atmo-entry' })

    expect(
      classifyLanderEvent(makeLander({ name: 'Eagle', lander_type: 'L' }), 'luna')
    ).toEqual({ kind: 'landing', profile: 'vacuum-landing' })
  })

  it('computes telemetry phase labels across all 7 event animation profiles', () => {
    const profiles = [
      'orbital-launch',
      'vacuum-landing',
      'atmo-entry',
      'comet-bounce',
      'kinetic-impact',
      'atmo-plunge',
      'orbit-capture',
    ] as const
    for (const profile of profiles) {
      const early = getEventFrameState(profile, 0.05)
      const late = getEventFrameState(profile, 0.95)
      expect(early.phase.length).toBeGreaterThan(3)
      expect(late.phase.length).toBeGreaterThan(3)
      expect(early.phase).not.toBe(late.phase)
    }
  })
})
