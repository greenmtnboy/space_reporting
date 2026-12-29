/**
 * Shared Keplerian orbital & launch-to-orbit geometry for the 3D globe view.
 *
 * Pure TypeScript with zero Three.js dependencies so the Web Worker
 * (`geometryWorker.ts`), main-thread orbit renderer (`useOrbits.ts`),
 * satellite markers (`useSatelliteMarkers.ts`), and Vitest unit tests all
 * share one exact mathematical source of truth.
 *
 * Coordinate convention matching `GlobeCanvas.vue` / `useGlobe.ts`:
 *   Globe (Three.js) X =  r * cos(lat) * cos(lng)   (= ECI/ECEF +X)
 *   Globe (Three.js) Y =  r * sin(lat)              (= ECI/ECEF +Z, North Pole)
 *   Globe (Three.js) Z = -r * cos(lat) * sin(lng)   (= ECI/ECEF -Y)
 */

export const EARTH_RADIUS_KM = 6371
export const GLOBE_RADIUS = 1
export const KM_TO_UNITS = GLOBE_RADIUS / EARTH_RADIUS_KM
export const ORBIT_SEGMENTS = 128
export const LAUNCH_LINE_SEGMENTS = 96
export const SURFACE_BIAS = 0.0005

const DEG2RAD = Math.PI / 180
const TWO_PI = Math.PI * 2
const HISTORICAL_BURN_ARC_RAD = 28 * DEG2RAD

export type OrbitType = 'LEO' | 'MEO' | 'GEO' | 'HEO' | 'ESCAPE'

export interface OrbitSatelliteInput {
  jcat: string
  perigee: number
  apogee: number
  inc: number
  launch_site_latitude: number
  launch_site_longitude: number
  orbitType: OrbitType
  gp_perigee?: number | null
  gp_apogee?: number | null
  gp_inc?: number | null
  gp_raan_deg?: number | null
  gp_arg_perigee_deg?: number | null
  gp_mean_anomaly_deg?: number | null
  gp_eccentricity?: number | null
}

export interface Vec3 {
  x: number
  y: number
  z: number
}

export interface OrbitalFrame {
  isEscape: boolean
  hasGp: boolean
  /** Semi-major axis in Three.js globe units */
  a: number
  /** Semi-minor axis in Three.js globe units */
  b: number
  /** Visual orbital eccentricity matching clamped apsides (0 <= e < 1) */
  e: number
  /** Semi-latus rectum a * (1 - e^2) in globe units */
  pSlr: number
  /** Inclination in radians */
  inclinationRad: number
  /** RAAN (longitude of ascending node) in radians */
  raanRad: number
  /** Argument of perigee in radians */
  argPerigeeRad: number
  /** Orthonormal perifocal basis vectors in Three.js globe coordinates */
  P: Vec3
  Q: Vec3
  H: Vec3
  /** True anomaly (rad) where launch arc merges tangentially into orbit */
  insertionTrueAnomaly: number
  /** Launch site out-of-plane elevation angle relative to orbital plane (rad) */
  launchOutOfPlaneRad: number
  /** Launch site projected true anomaly inside orbital plane (rad) */
  launchSiteTrueAnomaly: number
  /** Positive prograde angular sweep from launch site to insertion (rad) */
  launchSweepRad: number
}

/** Deterministic 0..1 hash for repeatable tie-breaking (e.g., asc/desc launch branch). */
export function hashString(str: string): number {
  let hash = 0
  for (let i = 0; i < str.length; i++) {
    hash = ((hash << 5) - hash) + str.charCodeAt(i)
    hash = hash & hash
  }
  return (hash & 0xffff) / 0xffff
}

/** Convert geodetic lat/lng (deg) + altitude (km) to Three.js globe coordinates. */
export function latLngAltToGlobe(latDeg: number, lngDeg: number, altitudeKm: number): Vec3 {
  const latRad = latDeg * DEG2RAD
  const lngRad = lngDeg * DEG2RAD
  const cosLat = Math.cos(latRad)
  const radius = GLOBE_RADIUS + altitudeKm * KM_TO_UNITS
  return {
    x: radius * cosLat * Math.cos(lngRad),
    y: radius * Math.sin(latRad),
    z: -radius * cosLat * Math.sin(lngRad)
  }
}

/** Unit vector on the globe sphere at (latDeg, lngDeg) in Three.js coordinates. */
function latLngToUnitGlobe(latDeg: number, lngDeg: number): Vec3 {
  const latRad = latDeg * DEG2RAD
  const lngRad = lngDeg * DEG2RAD
  const cosLat = Math.cos(latRad)
  return {
    x: cosLat * Math.cos(lngRad),
    y: Math.sin(latRad),
    z: -cosLat * Math.sin(lngRad)
  }
}

function dot(u: Vec3, v: Vec3): number {
  return u.x * v.x + u.y * v.y + u.z * v.z
}

/** Map right-handed ECI vector (X, Y, Z) to Three.js globe coordinates (X, Z, -Y). */
function eciToGlobe(ex: number, ey: number, ez: number): Vec3 {
  return { x: ex, y: ez, z: -ey }
}

/** Effective perigee/apogee/inclination, preferring live CelesTrak GP when available. */
export function getEffectiveApsides(satellite: OrbitSatelliteInput): {
  perigeeKm: number
  apogeeKm: number
  incDeg: number
  hasGp: boolean
} {
  const hasGpOrbit =
    satellite.gp_perigee != null &&
    Number.isFinite(satellite.gp_perigee) &&
    satellite.gp_apogee != null &&
    Number.isFinite(satellite.gp_apogee) &&
    satellite.gp_inc != null &&
    Number.isFinite(satellite.gp_inc)

  const perigeeKm = hasGpOrbit ? (satellite.gp_perigee as number) : satellite.perigee
  const apogeeKm = hasGpOrbit ? (satellite.gp_apogee as number) : satellite.apogee
  const incDeg = hasGpOrbit ? (satellite.gp_inc as number) : satellite.inc
  const hasGp =
    satellite.gp_raan_deg != null && Number.isFinite(satellite.gp_raan_deg)

  return { perigeeKm, apogeeKm, incDeg, hasGp }
}

export function classifyOrbitType(perigeeKm: number, apogeeKm: number): OrbitType {
  if (!Number.isFinite(apogeeKm) || !Number.isFinite(perigeeKm) || apogeeKm < 0 || perigeeKm < 0) {
    return 'ESCAPE'
  }
  const avgAltitude = (perigeeKm + apogeeKm) / 2
  if (avgAltitude < 2000) return 'LEO'
  if (avgAltitude >= 35286 && avgAltitude <= 36286 && Math.abs(apogeeKm - perigeeKm) < 2000) {
    return 'GEO'
  }
  if (avgAltitude < 35786) return 'MEO'
  return 'HEO'
}

/**
 * Compute exact spherical-trig RAAN (rad) so an orbit of inclination `incRad`
 * passes directly over a launch site at `(latDeg, lngDeg)` whenever
 * `|lat| <= min(inc, 180 - inc)`. For dogleg launches (`|lat| > effectiveInc`),
 * places the orbit's apex directly at the launch site's longitude.
 */
export function computeLaunchTangentRaan(
  latDeg: number,
  lngDeg: number,
  incRad: number,
  ascending: boolean
): number {
  const latRad = latDeg * DEG2RAD
  const lngRad = lngDeg * DEG2RAD
  const sinInc = Math.sin(incRad)
  const cosInc = Math.cos(incRad)

  // Near-equatorial orbit: plane is equatorial regardless of RAAN
  if (Math.abs(sinInc) < 1e-4) {
    return lngRad
  }

  // Near-polar orbit (i ~= 90 deg): sin(lng - raan) = tan(lat) / tan(i) -> 0
  let deltaLng: number
  if (Math.abs(cosInc) < 1e-4) {
    deltaLng = 0
  } else {
    const ratio = (Math.tan(latRad) * cosInc) / sinInc
    deltaLng = Math.asin(Math.max(-1, Math.min(1, ratio)))
  }

  return ascending ? lngRad - deltaLng : lngRad - (Math.PI - deltaLng)
}

/** Solve Kepler's equation M = E - e * sin(E) for eccentric anomaly E (rad). */
export function solveKepler(meanAnomalyRad: number, e: number): number {
  // Normalize M to [-pi, pi]
  let M = ((meanAnomalyRad + Math.PI) % TWO_PI + TWO_PI) % TWO_PI - Math.PI
  let E = e < 0.8 ? M + e * Math.sin(M) : Math.sign(M || 1) * Math.PI
  for (let iter = 0; iter < 12; iter++) {
    const f = E - e * Math.sin(E) - M
    const fp = 1 - e * Math.cos(E)
    const delta = f / fp
    E -= delta
    if (Math.abs(delta) < 1e-11) break
  }
  return E
}

/** Convert true anomaly nu (rad) to eccentric anomaly E (rad) on an ellipse with eccentricity e. */
export function trueAnomalyToEccentricAnomaly(nu: number, e: number): number {
  const sqrtOneMinusE2 = Math.sqrt(Math.max(0, 1 - e * e))
  return Math.atan2(sqrtOneMinusE2 * Math.sin(nu), e + Math.cos(nu))
}

/** Build the complete Keplerian orbital frame and launch-to-orbit merge parameters. */
export function getOrbitalFrame(satellite: OrbitSatelliteInput): OrbitalFrame {
  const { perigeeKm: rawPerigee, apogeeKm: rawApogee, incDeg: rawInc, hasGp } =
    getEffectiveApsides(satellite)

  if (
    satellite.orbitType === 'ESCAPE' ||
    !Number.isFinite(rawApogee) ||
    !Number.isFinite(rawPerigee) ||
    rawApogee < 0 ||
    rawPerigee < 0
  ) {
    const zero: Vec3 = { x: 1, y: 0, z: 0 }
    return {
      isEscape: true,
      hasGp,
      a: 0,
      b: 0,
      e: 0,
      pSlr: 0,
      inclinationRad: 0,
      raanRad: 0,
      argPerigeeRad: 0,
      P: zero,
      Q: { x: 0, y: 1, z: 0 },
      H: { x: 0, y: 0, z: 1 },
      insertionTrueAnomaly: 0,
      launchOutOfPlaneRad: 0,
      launchSiteTrueAnomaly: 0,
      launchSweepRad: 0
    }
  }

  const perigeeKm = Math.max(rawPerigee, 100)
  const apogeeKm = Math.max(perigeeKm, Math.min(rawApogee, 100000))
  const rp = (EARTH_RADIUS_KM + perigeeKm) * KM_TO_UNITS
  const ra = (EARTH_RADIUS_KM + apogeeKm) * KM_TO_UNITS
  const a = (rp + ra) / 2
  const e = a > 0 ? Math.min(0.95, Math.max(0, (ra - rp) / (ra + rp))) : 0
  const b = a * Math.sqrt(1 - e * e)
  const pSlr = a * (1 - e * e)

  const clampedIncDeg = Number.isFinite(rawInc) ? Math.max(0, Math.min(180, rawInc)) : 0
  const inclinationRad = clampedIncDeg * DEG2RAD

  // RAAN: exact CelesTrak GP when available; otherwise exact spherical-trig launch-tangent plane
  const ascending = hashString(satellite.jcat) < 0.5
  const raanRad = hasGp
    ? (satellite.gp_raan_deg as number) * DEG2RAD
    : computeLaunchTangentRaan(
        satellite.launch_site_latitude,
        satellite.launch_site_longitude,
        inclinationRad,
        ascending
      )

  // Ascending-node basis (n, m, h) in ECI
  const cosO = Math.cos(raanRad)
  const sinO = Math.sin(raanRad)
  const cosI = Math.cos(inclinationRad)
  const sinI = Math.sin(inclinationRad)

  const nEci = { x: cosO, y: sinO, z: 0 }
  const mEci = { x: -sinO * cosI, y: cosO * cosI, z: sinI }
  const hEci = { x: sinO * sinI, y: -cosO * sinI, z: cosI }

  const nGlobe = eciToGlobe(nEci.x, nEci.y, nEci.z)
  const mGlobe = eciToGlobe(mEci.x, mEci.y, mEci.z)
  const H = eciToGlobe(hEci.x, hEci.y, hEci.z)

  const siteUnit = latLngToUnitGlobe(
    satellite.launch_site_latitude,
    satellite.launch_site_longitude
  )

  // Argument of perigee: real CelesTrak GP when available; otherwise place perigee at downrange
  // orbital insertion so historical elliptical/GTO/Molniya orbits insert naturally at perigee.
  let argPerigeeRad: number
  if (
    hasGp &&
    satellite.gp_arg_perigee_deg != null &&
    Number.isFinite(satellite.gp_arg_perigee_deg)
  ) {
    argPerigeeRad = satellite.gp_arg_perigee_deg * DEG2RAD
  } else {
    const uSite = Math.atan2(dot(siteUnit, mGlobe), dot(siteUnit, nGlobe))
    argPerigeeRad = uSite + HISTORICAL_BURN_ARC_RAD
  }

  // Perifocal unit basis P (toward perigee), Q (90 deg ahead in orbital motion) in globe space
  const cosW = Math.cos(argPerigeeRad)
  const sinW = Math.sin(argPerigeeRad)
  const P: Vec3 = {
    x: cosW * nGlobe.x + sinW * mGlobe.x,
    y: cosW * nGlobe.y + sinW * mGlobe.y,
    z: cosW * nGlobe.z + sinW * mGlobe.z
  }
  const Q: Vec3 = {
    x: -sinW * nGlobe.x + cosW * mGlobe.x,
    y: -sinW * nGlobe.y + cosW * mGlobe.y,
    z: -sinW * nGlobe.z + cosW * mGlobe.z
  }

  // Project launch site into perifocal frame (P, Q, H)
  const sP = dot(siteUnit, P)
  const sQ = dot(siteUnit, Q)
  const sH = Math.max(-1, Math.min(1, dot(siteUnit, H)))
  const launchOutOfPlaneRad = Math.asin(sH)
  const launchSiteTrueAnomaly = sP * sP + sQ * sQ > 1e-10 ? Math.atan2(sQ, sP) : 0

  // Realistic prograde ascent arc: short downrange burn (~28-48 deg) when in-plane,
  // gently widened when merging into a precessed CelesTrak plane or dogleg inclination.
  const avgAltKm = (perigeeKm + apogeeKm) / 2
  const altFraction = Math.min(1, Math.max(0, (avgAltKm - 400) / 35600))
  const baseSweepRad = (28 + 20 * altFraction) * DEG2RAD
  const outOfPlaneExtra = Math.abs(launchOutOfPlaneRad) * 1.15
  const launchSweepRad = Math.min(Math.PI * 0.95, baseSweepRad + outOfPlaneExtra)
  const insertionTrueAnomaly = launchSiteTrueAnomaly + launchSweepRad

  return {
    isEscape: false,
    hasGp,
    a,
    b,
    e,
    pSlr,
    inclinationRad,
    raanRad,
    argPerigeeRad,
    P,
    Q,
    H,
    insertionTrueAnomaly,
    launchOutOfPlaneRad,
    launchSiteTrueAnomaly,
    launchSweepRad
  }
}

/** Evaluate a point on the Keplerian ellipse (Earth at focus) at eccentric anomaly E (rad). */
export function evaluateOrbitAtEccentricAnomaly(frame: OrbitalFrame, E: number): Vec3 {
  const px = frame.a * (Math.cos(E) - frame.e)
  const qy = frame.b * Math.sin(E)
  return {
    x: px * frame.P.x + qy * frame.Q.x,
    y: px * frame.P.y + qy * frame.Q.y,
    z: px * frame.P.z + qy * frame.Q.z
  }
}

/**
 * Generate closed Keplerian orbit polyline starting at the exact launch-insertion point
 * so `orbitProgress` unfurls smoothly forward from the tip of the launch arc.
 */
export function generateOrbitPoints(
  satellite: OrbitSatelliteInput,
  segments: number = ORBIT_SEGMENTS
): Float32Array {
  const frame = getOrbitalFrame(satellite)
  if (frame.isEscape) {
    const start = latLngAltToGlobe(
      satellite.launch_site_latitude,
      satellite.launch_site_longitude,
      Math.max(satellite.perigee || 200, 200)
    )
    return new Float32Array([
      start.x, start.y, start.z,
      start.x * 3, start.y * 3, start.z * 3
    ])
  }

  const startE = trueAnomalyToEccentricAnomaly(frame.insertionTrueAnomaly, frame.e)
  const numPoints = segments + 1
  const positions = new Float32Array(numPoints * 3)

  for (let i = 0; i < numPoints; i++) {
    const E = startE + (i / segments) * TWO_PI
    const pt = evaluateOrbitAtEccentricAnomaly(frame, E)
    positions[i * 3] = pt.x
    positions[i * 3 + 1] = pt.y
    positions[i * 3 + 2] = pt.z
  }

  return positions
}

/**
 * Generate a C^1-tangent launch-to-orbit trajectory from the launch pad on Earth's surface
 * to the exact orbital insertion point (`orbitPositions[0..2]`).
 *
 * - Radius uses quadratic ease-out `f(t) = t*(2 - t)` against the true-focus orbit radius
 *   `r_orb(nu(t)) = p / (1 + e cos nu)`, so `R(1) = r_orb` and `R'(1) = r_orb'`.
 * - Out-of-plane angle uses cubic Hermite `psi(t) = psi_0 * (1 - t)^2 * (1 + 2t)`, so
 *   `psi(1) = 0` and `psi'(1) = 0` (and `psi(t) === 0` identically for in-plane launches).
 */
export function generateLaunchTrackPoints(
  satellite: OrbitSatelliteInput,
  progress: number = 1.0,
  segments: number = LAUNCH_LINE_SEGMENTS
): Float32Array {
  const frame = getOrbitalFrame(satellite)
  const clampedProgress = Math.max(0, Math.min(1, progress))

  if (frame.isEscape) {
    const pad = latLngAltToGlobe(
      satellite.launch_site_latitude,
      satellite.launch_site_longitude,
      0
    )
    const targetAlt = Math.max(satellite.perigee || 200, 200) * clampedProgress
    const tip = latLngAltToGlobe(
      satellite.launch_site_latitude,
      satellite.launch_site_longitude,
      targetAlt
    )
    return new Float32Array([pad.x, pad.y, pad.z, tip.x, tip.y, tip.z])
  }

  const numSteps = Math.max(2, Math.ceil(segments * clampedProgress))
  const totalPoints = numSteps + 1
  const positions = new Float32Array(totalPoints * 3)

  const rStart = GLOBE_RADIUS + SURFACE_BIAS
  const psiStart = frame.launchOutOfPlaneRad
  const nuStart = frame.launchSiteTrueAnomaly
  const sweep = frame.launchSweepRad
  const { pSlr, e, P, Q, H } = frame

  for (let i = 0; i <= numSteps; i++) {
    const t = (i / numSteps) * clampedProgress
    const nu = nuStart + t * sweep
    const cosNu = Math.cos(nu)
    const sinNu = Math.sin(nu)

    // True Keplerian focus radius at current true anomaly
    const rOrbit = pSlr / Math.max(1e-4, 1 + e * cosNu)
    const altT = t * (2 - t)
    const r = rStart + (rOrbit - rStart) * altT

    const oneMinusT = 1 - t
    const psi = psiStart * oneMinusT * oneMinusT * (1 + 2 * t)
    const cosPsi = Math.cos(psi)
    const sinPsi = Math.sin(psi)

    const pComp = r * cosPsi * cosNu
    const qComp = r * cosPsi * sinNu
    const hComp = r * sinPsi

    positions[i * 3] = pComp * P.x + qComp * Q.x + hComp * H.x
    positions[i * 3 + 1] = pComp * P.y + qComp * Q.y + hComp * H.y
    positions[i * 3 + 2] = pComp * P.z + qComp * Q.z + hComp * H.z
  }

  return positions
}

/**
 * Compute 3D satellite marker position on its Keplerian orbit.
 * Uses real CelesTrak GP mean anomaly (via Kepler's equation) when available,
 * otherwise a deterministic phase from `jcat`.
 */
export function getSatelliteMarkerPosition(satellite: OrbitSatelliteInput): Vec3 {
  const frame = getOrbitalFrame(satellite)
  if (frame.isEscape) {
    return latLngAltToGlobe(
      satellite.launch_site_latitude,
      satellite.launch_site_longitude,
      Math.max(satellite.perigee || 200, 200)
    )
  }

  const meanAnomalyRad =
    satellite.gp_mean_anomaly_deg != null && Number.isFinite(satellite.gp_mean_anomaly_deg)
      ? satellite.gp_mean_anomaly_deg * DEG2RAD
      : hashString(satellite.jcat) * TWO_PI

  const E = solveKepler(meanAnomalyRad, frame.e)
  return evaluateOrbitAtEccentricAnomaly(frame, E)
}
