import type { LaunchOrbitRegime } from '../composables/useCosmicData'

export type PropellantType = 'kerolox' | 'hydrolox' | 'methalox' | 'hypergolic' | 'solid'

export interface LaunchSample {
  tSec: number
  altKm: number
  downrangeKm: number
  velKmS: number
  vRadialKmS: number
  vTangentialKmS: number
  gLoad: number
  dynPressKpa: number
  atmRatio: number
  pitchRad: number // angle above local horizontal (PI/2 = vertical)
  throttle: number // 0..1
  stage: 1 | 0 | 2 | 3 // 0 = stage sep coast, 3 = post-SECO orbital flight
  phase: string
  apogeeKm: number | null // null = hyperbolic escape (C3 > 0)
  boosterAltKm: number | null
  boosterDownrangeKm: number | null
  hasSolidBoosters: boolean
}

export interface LaunchTrajectory {
  regime: LaunchOrbitRegime
  propellant: PropellantType
  samples: LaunchSample[]
  totalSec: number
  mecoSec: number
  secoSec: number
  maxQSec: number
  maxQKpa: number
  maxQAltKm: number
  maxAltKm: number
  maxDownrangeKm: number
  finalVelKmS: number
  finalApogeeKm: number | null
  accent: string
}

// WGS84 Earth physical constants
const R_EARTH_M = 6_371_000
const MU_EARTH = 3.986004418e14 // m^3 / s^2
const G0 = 9.80665 // m / s^2
const RHO_0 = 1.225 // kg / m^3 at sea level
const EARTH_ROT_BOOST_MS = 408 // m/s eastward boost (~Cape Canaveral 28.5 deg N)

/**
 * Piecewise US Standard Atmosphere 1976 density/pressure ratio rho(h)/rho_0:
 * - Troposphere (0..11 km): steeper cooling -> effective H ~ 7,500 m
 * - Lower stratosphere (11..32 km): cold isothermal tropopause -> H ~ 6,350 m
 * - Upper stratosphere / mesosphere (32..120 km): H ~ 7,100 m
 */
function atmosphereRatio(altM: number): number {
  if (altM <= 0) return 1
  if (altM >= 130_000) return 0
  if (altM <= 11_000) {
    return Math.exp(-altM / 7_500)
  }
  const at11 = Math.exp(-11_000 / 7_500)
  if (altM <= 32_000) {
    return at11 * Math.exp(-(altM - 11_000) / 6_350)
  }
  const at32 = at11 * Math.exp(-21_000 / 6_350)
  return at32 * Math.exp(-(altM - 32_000) / 7_100)
}

interface PropellantSpec {
  ispSl: number
  ispVac: number
  s2IspVac: number
}

const PROPELLANT_SPECS: Record<PropellantType, PropellantSpec> = {
  kerolox: { ispSl: 282, ispVac: 311, s2IspVac: 348 },
  methalox: { ispSl: 330, ispVac: 363, s2IspVac: 382 },
  hydrolox: { ispSl: 366, ispVac: 412, s2IspVac: 452 },
  hypergolic: { ispSl: 275, ispVac: 304, s2IspVac: 326 },
  solid: { ispSl: 252, ispVac: 282, s2IspVac: 295 },
}

export function inferPropellant(vehicleName: string | null | undefined): {
  propellant: PropellantType
  hasSolidBoosters: boolean
} {
  const v = String(vehicleName || '').toLowerCase()
  if (/starship|super heavy|new glenn|vulcan|terran|zhuque-2|neutron/.test(v)) {
    return { propellant: 'methalox', hasSolidBoosters: /vulcan/.test(v) }
  }
  if (/sls|space shuttle|shuttle|ariane\s*[56]|delta\s*iv|h-ii|h3\b|centaur|long march 5|chang zheng 5|saturn\s*i\b/.test(v)) {
    return {
      propellant: 'hydrolox',
      hasSolidBoosters: /sls|shuttle|ariane\s*[56]|h-ii|h3\b/.test(v),
    }
  }
  if (/proton|chang zheng [234]|long march [234]|titan|ariane\s*[1-4]|tsiklon|dnepr|rokot|kosmos/.test(v)) {
    return { propellant: 'hypergolic', hasSolidBoosters: /titan\s*(iii|iv)/.test(v) }
  }
  if (/vega|minotaur|scout|epsilon|kuaizhou|jielong|pegasus|taurus|lijian|gravity-1/.test(v)) {
    return { propellant: 'solid', hasSolidBoosters: true }
  }
  // Kerolox default (Falcon 9, Falcon Heavy, Saturn V, Soyuz, Electron, Atlas V, Antares, CZ-6/7/8/10)
  return {
    propellant: 'kerolox',
    hasSolidBoosters: /atlas\s*v|delta\s*ii|pslv|gslv/.test(v),
  }
}

interface RegimeTarget {
  targetAltKm: number
  targetInertialVelKmS: number
  kickPitchDeg: number // pitchover kick from vertical
  s2PropFraction: number // mass tuning for high-energy upper stage
  accent: string
  finalPhaseLabel: string
}

const REGIME_TARGETS: Record<LaunchOrbitRegime, RegimeTarget> = {
  leo: {
    targetAltKm: 260,
    targetInertialVelKmS: 7.76,
    kickPitchDeg: 79.5,
    s2PropFraction: 0.87,
    accent: '#38bdf8',
    finalPhaseLabel: 'SECO · LEO INSERTION',
  },
  meo: {
    targetAltKm: 320,
    targetInertialVelKmS: 9.05,
    kickPitchDeg: 80.5,
    s2PropFraction: 0.915,
    accent: '#38bdf8',
    finalPhaseLabel: 'MEO TRANSFER INJECTION',
  },
  geo: {
    targetAltKm: 310,
    targetInertialVelKmS: 10.18,
    kickPitchDeg: 80.0,
    s2PropFraction: 0.938,
    accent: '#60a5fa',
    finalPhaseLabel: 'GTO / GEO TRANSFER BURN',
  },
  lunar: {
    targetAltKm: 290,
    targetInertialVelKmS: 10.88,
    kickPitchDeg: 80.0,
    s2PropFraction: 0.952,
    accent: '#7dd3fc',
    finalPhaseLabel: 'TLI · TRANSLUNAR INJECTION',
  },
  'deep-space': {
    targetAltKm: 280,
    targetInertialVelKmS: 11.45,
    kickPitchDeg: 80.2,
    s2PropFraction: 0.962,
    accent: '#a78bfa',
    finalPhaseLabel: 'EARTH ESCAPE · HELIOCENTRIC',
  },
}

const trajectoryCache = new Map<string, LaunchTrajectory>()

function computeApogeeKm(rMeters: number, vInertialMs: number): number | null {
  const energy = 0.5 * vInertialMs * vInertialMs - MU_EARTH / rMeters
  if (energy >= 0) return null // Hyperbolic escape (C3 >= 0)
  const semiMajorAxis = -MU_EARTH / (2 * energy)
  // Approximate apogee from semi-major axis assuming current point is near perigee at insertion
  const apogeeR = Math.max(rMeters, 2 * semiMajorAxis - rMeters)
  return Math.max(0, (apogeeR - R_EARTH_M) / 1000)
}

export function simulateLaunchTrajectory(
  regime: LaunchOrbitRegime = 'leo',
  propellant: PropellantType = 'kerolox',
  hasSolidBoosters = false
): LaunchTrajectory {
  const cacheKey = `${regime}:${propellant}:${hasSolidBoosters ? 1 : 0}`
  const cached = trajectoryCache.get(cacheKey)
  if (cached) return cached

  const spec = PROPELLANT_SPECS[propellant]
  const target = REGIME_TARGETS[regime]

  // Realistic Falcon-9-class 2-stage mass budget (scaled cleanly so all regimes achieve real orbital velocity)
  const s1DryMass = 25_600
  const s1PropMass = 408_000
  const s2WetMass = 115_000
  const s2PropMass = s2WetMass * target.s2PropFraction
  const s2DryAndPayload = s2WetMass - s2PropMass

  let s1PropLeft = s1PropMass
  let s2PropLeft = s2PropMass
  let mass = s1DryMass + s1PropLeft + s2WetMass

  // Thrust calibrated for realistic liftoff TWR (~1.38) and vacuum gain
  const s1ThrustSl = mass * G0 * 1.38
  const s1ThrustVac = s1ThrustSl * (spec.ispVac / spec.ispSl)
  const s2ThrustVac = s2WetMass * G0 * 0.92

  const cdArea = 0.34 * 10.5 // Cd * frontal area (m^2)
  const dt = 0.5 // 0.5s RK2-style step for crisp accuracy, recorded every 1.0s

  // Polar state in Earth-centered 2D launch plane
  let r = R_EARTH_M
  let theta = 0
  let vr = 0
  let vThetaRel = 0 // horizontal speed relative to rotating Earth surface
  let pitchRad = Math.PI / 2 // 90 deg = straight up

  let stage: 1 | 0 | 2 | 3 = 1
  let mecoSec = 0
  let sepTimer = 0
  let secoSec = 0
  let postSecoTimer = 0
  let maxQSec = 0
  let maxQKpa = 0
  let maxQAltKm = 0

  // Separated Stage 1 ballistic tracker
  let boosterR: number | null = null
  let boosterTheta: number | null = null
  let boosterVr = 0
  let boosterVTheta = 0

  const samples: LaunchSample[] = []
  const maxSteps = 2200 // up to 1100 seconds

  for (let step = 0; step <= maxSteps; step++) {
    const tSec = step * dt
    const altM = Math.max(0, r - R_EARTH_M)
    const altKm = altM / 1000
    const atmRatio = atmosphereRatio(altM)
    const rho = RHO_0 * atmRatio

    const vRel = Math.hypot(vr, vThetaRel)
    const vThetaInertial = vThetaRel + EARTH_ROT_BOOST_MS * (r / R_EARTH_M)
    const vInertial = Math.hypot(vr, vThetaInertial)
    const dynPressPa = 0.5 * rho * vRel * vRel
    const dynPressKpa = dynPressPa / 1000

    if (dynPressKpa > maxQKpa) {
      maxQKpa = dynPressKpa
      maxQSec = tSec
      maxQAltKm = altKm
    }

    // Determine throttle & pitch guidance
    let thrustN = 0
    let throttle = 0
    let mdot = 0

    if (stage === 1) {
      // Realistic Max-Q throttle bucket (78% near peak aerodynamic load ~9-16 km) and 4.2g limiter near MECO
      throttle = dynPressKpa > 24 && altKm >= 8 && altKm <= 17 ? 0.78 : 1.0
      const rawThrust = s1ThrustVac - (s1ThrustVac - s1ThrustSl) * atmRatio
      const maxAccelThrust = mass * 4.2 * G0
      thrustN = Math.min(rawThrust * throttle, maxAccelThrust)
      throttle = rawThrust > 0 ? thrustN / rawThrust : 0
      const ispEff = spec.ispVac - (spec.ispVac - spec.ispSl) * atmRatio
      mdot = thrustN / (ispEff * G0)

      // Gravity turn guidance: vertical tower clear -> smooth pitch kick -> prograde gravity turn
      if (tSec < 10) {
        pitchRad = Math.PI / 2
      } else if (tSec < 24) {
        const u = (tSec - 10) / 14
        const kickRad = (target.kickPitchDeg * Math.PI) / 180
        pitchRad = Math.PI / 2 + (kickRad - Math.PI / 2) * (u * u * (3 - 2 * u))
      } else if (vRel > 40) {
        const prograde = Math.atan2(vr, Math.max(1, vThetaRel))
        // Gently follow prograde gravity turn without pitching below 18 deg before MECO
        pitchRad += (Math.max(0.32, prograde) - pitchRad) * Math.min(1, dt * 0.45)
      }
    } else if (stage === 0) {
      // 6-second stage separation coast
      throttle = 0
      thrustN = 0
      if (vRel > 10) {
        pitchRad = Math.atan2(vr, Math.max(1, vThetaRel))
      }
    } else if (stage === 2) {
      // Stage 2 vacuum burn with smooth closed-loop altitude + radial velocity guidance
      const maxAccelThrust = mass * 3.8 * G0
      thrustN = Math.min(s2ThrustVac, maxAccelThrust)
      throttle = thrustN / s2ThrustVac
      mdot = thrustN / (spec.s2IspVac * G0)

      // Compute desired pitch to gently level out at targetAltKm while building horizontal speed
      const altErrKm = target.targetAltKm - altKm
      const desiredVr = Math.max(-180, Math.min(950, altErrKm * 6.5))
      const vrErr = desiredVr - vr
      const accelMag = Math.max(1, thrustN / mass)
      const gLocal = MU_EARTH / (r * r)
      const centripetal = (vThetaInertial * vThetaInertial) / r
      const neededRadialAccel = Math.max(0, gLocal - centripetal) + vrErr * 0.045
      const sinPitch = Math.max(-0.18, Math.min(0.68, neededRadialAccel / accelMag))
      const targetPitch = Math.asin(sinPitch)
      pitchRad += (targetPitch - pitchRad) * Math.min(1, dt * 0.6)
    } else {
      // Post-SECO orbital coast
      throttle = 0
      thrustN = 0
      pitchRad = Math.atan2(vr, Math.max(1, vThetaInertial))
    }

    const gLoad = thrustN / (mass * G0)
    const apogeeKm = vInertial > 6500 ? computeApogeeKm(r, vInertial) : Math.max(altKm, altKm + (vr > 0 ? (vr * vr) / (2 * G0) / 1000 : 0))

    // Physics-derived phase label
    let phase: string
    if (stage === 1) {
      if (tSec < 11) phase = 'LIFTOFF · IGNITION'
      else if (tSec < 28) phase = 'PITCHOVER · GRAVITY TURN'
      else if (dynPressKpa > 22 && altKm < 22) phase = 'MAX-Q · THROTTLE BUCKET'
      else if (altKm < 55) phase = 'SUPERSONIC ASCENT'
      else phase = 'HIGH-ALTITUDE S1 BURN'
    } else if (stage === 0) {
      phase = 'MECO · STAGE SEPARATION'
    } else if (stage === 2) {
      if (tSec - mecoSec < 22) phase = 'STAGE 2 IGNITION'
      else if (altKm > 105 && tSec - mecoSec < 65) phase = 'FAIRING SEP · VACUUM BURN'
      else if (regime === 'deep-space' || regime === 'lunar') phase = 'HIGH-ENERGY INJECTION BURN'
      else if (regime === 'geo' || regime === 'meo') phase = 'TRANSFER ORBIT BURN'
      else phase = 'STAGE 2 ORBITAL INSERTION'
    } else {
      phase = target.finalPhaseLabel
    }

    // Record sample once per simulated second
    if (step % 2 === 0) {
      samples.push({
        tSec,
        altKm,
        downrangeKm: (theta * R_EARTH_M) / 1000,
        velKmS: vInertial / 1000,
        vRadialKmS: vr / 1000,
        vTangentialKmS: vThetaInertial / 1000,
        gLoad,
        dynPressKpa,
        atmRatio,
        pitchRad,
        throttle,
        stage,
        phase,
        apogeeKm,
        boosterAltKm: boosterR != null ? Math.max(0, (boosterR - R_EARTH_M) / 1000) : null,
        boosterDownrangeKm: boosterTheta != null ? (boosterTheta * R_EARTH_M) / 1000 : null,
        hasSolidBoosters,
      })
    }

    // Advance state by dt using spherical-Earth polar equations of motion
    const gLocal = MU_EARTH / (r * r)
    const dragN = dynPressPa * cdArea
    const dragR = vRel > 0.1 ? -dragN * (vr / vRel) : 0
    const dragT = vRel > 0.1 ? -dragN * (vThetaRel / vRel) : 0

    const thrustR = thrustN * Math.sin(pitchRad)
    const thrustT = thrustN * Math.cos(pitchRad)

    // Centrifugal acceleration uses inertial tangential velocity
    const ar = (thrustR + dragR) / mass - gLocal + (vThetaInertial * vThetaInertial) / r
    const at = (thrustT + dragT) / mass - (vr * vThetaInertial) / r

    vr += ar * dt
    vThetaRel += at * dt
    r += vr * dt
    if (r < R_EARTH_M) {
      r = R_EARTH_M
      vr = Math.max(0, vr)
    }
    theta += (vThetaRel / r) * dt

    // Integrate separated Stage 1 ballistic trajectory after MECO
    if (boosterR != null && boosterTheta != null) {
      const bAlt = Math.max(0, boosterR - R_EARTH_M)
      const bRho = RHO_0 * atmosphereRatio(bAlt)
      const bVRel = Math.hypot(boosterVr, boosterVTheta)
      const bDrag = 0.5 * bRho * bVRel * bVRel * (cdArea * 1.4)
      const bG = MU_EARTH / (boosterR * boosterR)
      const bVInert = boosterVTheta + EARTH_ROT_BOOST_MS * (boosterR / R_EARTH_M)
      const bAr = (bVRel > 1 ? (-bDrag * boosterVr) / (bVRel * s1DryMass) : 0) - bG + (bVInert * bVInert) / boosterR
      const bAt = (bVRel > 1 ? (-bDrag * boosterVTheta) / (bVRel * s1DryMass) : 0) - (boosterVr * bVInert) / boosterR
      boosterVr += bAr * dt
      boosterVTheta += bAt * dt
      boosterR += boosterVr * dt
      boosterTheta += (boosterVTheta / Math.max(R_EARTH_M, boosterR)) * dt
      if (boosterR < R_EARTH_M) {
        boosterR = R_EARTH_M
        boosterVr = 0
        boosterVTheta = 0
      }
    }

    // Propellant consumption & stage transitions
    if (stage === 1) {
      s1PropLeft = Math.max(0, s1PropLeft - mdot * dt)
      mass = s1DryMass + s1PropLeft + s2WetMass
      if (s1PropLeft <= 0) {
        stage = 0
        mecoSec = tSec
        sepTimer = 0
        // Spawn separated Stage 1 booster at exact MECO state with gentle retro-push
        boosterR = r
        boosterTheta = theta
        boosterVr = vr - 8
        boosterVTheta = vThetaRel - 12
        mass = s2DryAndPayload + s2PropLeft
      }
    } else if (stage === 0) {
      sepTimer += dt
      if (sepTimer >= 6.0) {
        stage = 2
      }
    } else if (stage === 2) {
      s2PropLeft = Math.max(0, s2PropLeft - mdot * dt)
      mass = s2DryAndPayload + s2PropLeft
      const vNowInertialKmS = Math.hypot(vr, vThetaRel + EARTH_ROT_BOOST_MS * (r / R_EARTH_M)) / 1000
      if (vNowInertialKmS >= target.targetInertialVelKmS || s2PropLeft <= 0) {
        stage = 3
        secoSec = tSec
        postSecoTimer = 0
      }
    } else if (stage === 3) {
      postSecoTimer += dt
      if (postSecoTimer >= 42) break
    }
  }

  const last = samples[samples.length - 1]
  const maxAltKm = samples.reduce((m, s) => Math.max(m, s.altKm), 1)
  const maxDownrangeKm = samples.reduce((m, s) => Math.max(m, s.downrangeKm), 1)

  const traj: LaunchTrajectory = {
    regime,
    propellant,
    samples,
    totalSec: last?.tSec || 540,
    mecoSec,
    secoSec: secoSec || last?.tSec || 500,
    maxQSec,
    maxQKpa,
    maxQAltKm,
    maxAltKm,
    maxDownrangeKm,
    finalVelKmS: last?.velKmS || target.targetInertialVelKmS,
    finalApogeeKm: last?.apogeeKm ?? null,
    accent: target.accent,
  }
  trajectoryCache.set(cacheKey, traj)
  return traj
}

function lerp(a: number, b: number, u: number): number {
  return a + (b - a) * u
}

export function sampleLaunchAt(traj: LaunchTrajectory, progress: number): LaunchSample {
  const t = Math.max(0, Math.min(1, progress))
  const list = traj.samples
  if (list.length === 0) {
    throw new Error('Empty launch trajectory')
  }
  const fIdx = t * (list.length - 1)
  const i0 = Math.floor(fIdx)
  const i1 = Math.min(list.length - 1, i0 + 1)
  const u = fIdx - i0
  const a = list[i0]
  const b = list[i1]
  return {
    tSec: lerp(a.tSec, b.tSec, u),
    altKm: lerp(a.altKm, b.altKm, u),
    downrangeKm: lerp(a.downrangeKm, b.downrangeKm, u),
    velKmS: lerp(a.velKmS, b.velKmS, u),
    vRadialKmS: lerp(a.vRadialKmS, b.vRadialKmS, u),
    vTangentialKmS: lerp(a.vTangentialKmS, b.vTangentialKmS, u),
    gLoad: lerp(a.gLoad, b.gLoad, u),
    dynPressKpa: lerp(a.dynPressKpa, b.dynPressKpa, u),
    atmRatio: lerp(a.atmRatio, b.atmRatio, u),
    pitchRad: lerp(a.pitchRad, b.pitchRad, u),
    throttle: lerp(a.throttle, b.throttle, u),
    stage: u < 0.5 ? a.stage : b.stage,
    phase: u < 0.5 ? a.phase : b.phase,
    apogeeKm: a.apogeeKm != null && b.apogeeKm != null ? lerp(a.apogeeKm, b.apogeeKm, u) : b.apogeeKm,
    boosterAltKm:
      a.boosterAltKm != null && b.boosterAltKm != null ? lerp(a.boosterAltKm, b.boosterAltKm, u) : b.boosterAltKm,
    boosterDownrangeKm:
      a.boosterDownrangeKm != null && b.boosterDownrangeKm != null
        ? lerp(a.boosterDownrangeKm, b.boosterDownrangeKm, u)
        : b.boosterDownrangeKm,
    hasSolidBoosters: a.hasSolidBoosters,
  }
}
