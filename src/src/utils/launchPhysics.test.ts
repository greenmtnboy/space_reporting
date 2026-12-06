import { describe, expect, it } from 'vitest'
import { inferPropellant, sampleLaunchAt, simulateLaunchTrajectory } from './launchPhysics'

describe('launchPhysics 2D spherical-Earth rocket ascent integrator', () => {
  it('classifies rocket propellants and solid boosters accurately', () => {
    expect(inferPropellant('Falcon 9')).toEqual({ propellant: 'kerolox', hasSolidBoosters: false })
    expect(inferPropellant('Starship')).toEqual({ propellant: 'methalox', hasSolidBoosters: false })
    expect(inferPropellant('New Glenn 7x2')).toEqual({ propellant: 'methalox', hasSolidBoosters: false })
    expect(inferPropellant('SLS Block 1')).toEqual({ propellant: 'hydrolox', hasSolidBoosters: true })
    expect(inferPropellant('Ariane 5ECA+')).toEqual({ propellant: 'hydrolox', hasSolidBoosters: true })
    expect(inferPropellant('Chang Zheng 3B')).toEqual({ propellant: 'hypergolic', hasSolidBoosters: false })
    expect(inferPropellant('Vega C')).toEqual({ propellant: 'solid', hasSolidBoosters: true })
  })

  it('produces realistic LEO ascent physics (Tsiolkovsky G-load ramp, Max-Q, MECO/SECO, orbital speed)', () => {
    const traj = simulateLaunchTrajectory('leo', 'kerolox', false)

    // Realistic orbital velocity (~7.75 km/s) and orbital altitude (> 180 km)
    expect(traj.finalVelKmS).toBeGreaterThan(7.55)
    expect(traj.finalVelKmS).toBeLessThan(8.1)
    expect(traj.maxAltKm).toBeGreaterThan(180)
    expect(traj.maxAltKm).toBeLessThan(600)

    // Realistic Max-Q peak in lower stratosphere (~8-20 km, > 15 kPa)
    expect(traj.maxQAltKm).toBeGreaterThan(7)
    expect(traj.maxQAltKm).toBeLessThan(22)
    expect(traj.maxQKpa).toBeGreaterThan(15)
    expect(traj.maxQKpa).toBeLessThan(70)

    // Liftoff starts ~1.35-1.45g, ramps > 3.2g near MECO, drops to 0g during stage sep & post-SECO
    const liftoff = sampleLaunchAt(traj, 0)
    expect(liftoff.gLoad).toBeGreaterThan(1.25)
    expect(liftoff.gLoad).toBeLessThan(1.55)

    const preMeco = traj.samples.find((s) => s.stage === 1 && s.tSec >= traj.mecoSec - 6)
    expect(preMeco).toBeDefined()
    expect(preMeco!.gLoad).toBeGreaterThan(3.0)

    const sepCoast = traj.samples.find((s) => s.stage === 0)
    expect(sepCoast).toBeDefined()
    expect(sepCoast!.gLoad).toBe(0)
    expect(sepCoast!.boosterAltKm).not.toBeNull()

    const postSeco = sampleLaunchAt(traj, 1)
    expect(postSeco.stage).toBe(3)
    expect(postSeco.gLoad).toBe(0)
    expect(postSeco.atmRatio).toBe(0)
  })

  it('reaches monotonically higher orbital energy across LEO -> MEO -> GTO -> Lunar TLI -> Deep Space Escape', () => {
    const leo = simulateLaunchTrajectory('leo', 'kerolox')
    const meo = simulateLaunchTrajectory('meo', 'kerolox')
    const geo = simulateLaunchTrajectory('geo', 'kerolox')
    const lunar = simulateLaunchTrajectory('lunar', 'kerolox')
    const escape = simulateLaunchTrajectory('deep-space', 'kerolox')

    expect(meo.finalVelKmS).toBeGreaterThan(leo.finalVelKmS + 0.8)
    expect(geo.finalVelKmS).toBeGreaterThan(meo.finalVelKmS + 0.8)
    expect(lunar.finalVelKmS).toBeGreaterThan(geo.finalVelKmS + 0.4)
    expect(escape.finalVelKmS).toBeGreaterThan(11.1)

    // GTO achieves high apogee (> 15,000 km); Deep Space Escape achieves hyperbolic C3 >= 0 (apogeeKm === null)
    expect(geo.finalApogeeKm).not.toBeNull()
    expect(geo.finalApogeeKm!).toBeGreaterThan(15_000)
    expect(escape.finalApogeeKm).toBeNull()
  })
})
