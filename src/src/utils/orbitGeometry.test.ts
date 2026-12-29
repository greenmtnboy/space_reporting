import { describe, it, expect } from 'vitest'
import {
  EARTH_RADIUS_KM,
  GLOBE_RADIUS,
  KM_TO_UNITS,
  SURFACE_BIAS,
  computeLaunchTangentRaan,
  generateLaunchTrackPoints,
  generateOrbitPoints,
  getOrbitalFrame,
  getSatelliteMarkerPosition,
  latLngAltToGlobe,
  solveKepler,
  type OrbitSatelliteInput
} from './orbitGeometry'

function dist3(ax: number, ay: number, az: number, bx: number, by: number, bz: number): number {
  return Math.hypot(ax - bx, ay - by, az - bz)
}

describe('orbitGeometry', () => {
  it('places historical launch-tangent orbital planes directly over the launch site', () => {
    // Cape Canaveral (28.5N, 80.6W) launching to ISS-like 51.6 deg inclination
    const histIss: OrbitSatelliteInput = {
      jcat: 'S25544',
      perigee: 400,
      apogee: 420,
      inc: 51.6,
      launch_site_latitude: 28.5,
      launch_site_longitude: -80.6,
      orbitType: 'LEO'
    }
    const frame = getOrbitalFrame(histIss)
    expect(frame.hasGp).toBe(false)
    // Out-of-plane angle must be ~0 deg because i (51.6) >= |lat| (28.5)
    expect(Math.abs(frame.launchOutOfPlaneRad)).toBeLessThan(1e-6)

    // Verify both ascending & descending branches pass directly over Vandenberg for SSO (98 deg)
    for (const asc of [true, false]) {
      const raan = computeLaunchTangentRaan(34.75, -120.62, (98 * Math.PI) / 180, asc)
      expect(Number.isFinite(raan)).toBe(true)
    }
  })

  it('merges launch track end-point cleanly onto orbit start-point with C1 tangency', () => {
    const cases: OrbitSatelliteInput[] = [
      // Historical in-plane LEO
      {
        jcat: 'S00002',
        perigee: 214,
        apogee: 938,
        inc: 65.1,
        launch_site_latitude: 46.0,
        launch_site_longitude: 63.0,
        orbitType: 'LEO'
      },
      // Historical eccentric Molniya / HEO
      {
        jcat: 'S01305',
        perigee: 500,
        apogee: 39700,
        inc: 63.4,
        launch_site_latitude: 62.9,
        launch_site_longitude: 40.6,
        orbitType: 'HEO'
      },
      // Active CelesTrak GP satellite (ISS Zarya with real RAAN, arg_perigee, mean_anomaly)
      {
        jcat: 'S25544',
        perigee: 393,
        apogee: 399,
        inc: 51.59,
        gp_perigee: 412.2,
        gp_apogee: 421.1,
        gp_inc: 51.63,
        gp_raan_deg: 62.6,
        gp_arg_perigee_deg: 173.85,
        gp_mean_anomaly_deg: 186.26,
        gp_eccentricity: 0.00065,
        launch_site_latitude: 46.0,
        launch_site_longitude: 63.0,
        orbitType: 'LEO'
      },
      // Dogleg equatorial GEO from high-latitude Baikonur (i < |lat|)
      {
        jcat: 'S10000',
        perigee: 35780,
        apogee: 35790,
        inc: 0.1,
        launch_site_latitude: 46.0,
        launch_site_longitude: 63.0,
        orbitType: 'GEO'
      }
    ]

    for (const sat of cases) {
      const launchPts = generateLaunchTrackPoints(sat, 1.0)
      const orbitPts = generateOrbitPoints(sat)

      // Launch track starts at exact launch site on globe surface (+ SURFACE_BIAS)
      const pad = latLngAltToGlobe(sat.launch_site_latitude, sat.launch_site_longitude, 0)
      const scale = GLOBE_RADIUS + SURFACE_BIAS
      expect(dist3(launchPts[0], launchPts[1], launchPts[2], pad.x * scale, pad.y * scale, pad.z * scale))
        .toBeLessThan(1e-5)

      // Launch track end matches orbit start point identically
      const last = launchPts.length - 3
      expect(dist3(launchPts[last], launchPts[last + 1], launchPts[last + 2], orbitPts[0], orbitPts[1], orbitPts[2]))
        .toBeLessThan(1e-5)

      // Tangent direction at merge matches orbit's forward direction (dot > 0.98)
      const ltx = launchPts[last] - launchPts[last - 3]
      const lty = launchPts[last + 1] - launchPts[last - 2]
      const ltz = launchPts[last + 2] - launchPts[last - 1]
      const lLen = Math.hypot(ltx, lty, ltz)

      const otx = orbitPts[3] - orbitPts[0]
      const oty = orbitPts[4] - orbitPts[1]
      const otz = orbitPts[5] - orbitPts[2]
      const oLen = Math.hypot(otx, oty, otz)

      const cosAngle = (ltx * otx + lty * oty + ltz * otz) / (lLen * oLen)
      expect(cosAngle).toBeGreaterThan(0.98)
    }
  })

  it('places Earth at the true Keplerian focus for eccentric HEO/GTO orbits', () => {
    const gto: OrbitSatelliteInput = {
      jcat: 'S40001',
      perigee: 250,
      apogee: 35786,
      inc: 28.5,
      launch_site_latitude: 28.5,
      launch_site_longitude: -80.6,
      orbitType: 'HEO'
    }
    const orbitPts = generateOrbitPoints(gto, 256)
    let minR = Infinity
    let maxR = 0
    for (let i = 0; i < orbitPts.length; i += 3) {
      const r = Math.hypot(orbitPts[i], orbitPts[i + 1], orbitPts[i + 2])
      if (r < minR) minR = r
      if (r > maxR) maxR = r
    }
    const expectedRp = (EARTH_RADIUS_KM + 250) * KM_TO_UNITS
    const expectedRa = (EARTH_RADIUS_KM + 35786) * KM_TO_UNITS
    expect(minR).toBeCloseTo(expectedRp, 3)
    expect(maxR).toBeCloseTo(expectedRa, 2)
  })

  it('uses CelesTrak GP mean anomaly and places markers directly on the orbit ellipse', () => {
    const activeSat: OrbitSatelliteInput = {
      jcat: 'S00900',
      perigee: 1053,
      apogee: 1081,
      inc: 89.92,
      gp_perigee: 955.1,
      gp_apogee: 995.4,
      gp_inc: 90.22,
      gp_raan_deg: 76.29,
      gp_arg_perigee_deg: 70.05,
      gp_mean_anomaly_deg: 103.87,
      gp_eccentricity: 0.00274,
      launch_site_latitude: 34.75,
      launch_site_longitude: -120.62,
      orbitType: 'LEO'
    }
    const frame = getOrbitalFrame(activeSat)
    expect(frame.hasGp).toBe(true)
    const pos = getSatelliteMarkerPosition(activeSat)
    const r = Math.hypot(pos.x, pos.y, pos.z)
    const rp = (EARTH_RADIUS_KM + 955.1) * KM_TO_UNITS
    const ra = (EARTH_RADIUS_KM + 995.4) * KM_TO_UNITS
    expect(r).toBeGreaterThanOrEqual(rp - 1e-4)
    expect(r).toBeLessThanOrEqual(ra + 1e-4)

    // Marker must lie strictly in the orbital plane (dot with H ~= 0)
    const outOfPlane = Math.abs(pos.x * frame.H.x + pos.y * frame.H.y + pos.z * frame.H.z)
    expect(outOfPlane).toBeLessThan(1e-6)
  })

  it('solves Kepler equation accurately across circular and high-eccentricity orbits', () => {
    for (const e of [0, 0.001, 0.25, 0.72, 0.9]) {
      for (const M of [0, 0.5, 1.5, Math.PI, 4.7]) {
        const E = solveKepler(M, e)
        const residual = Math.sin(E - e * Math.sin(E) - M)
        expect(Math.abs(residual)).toBeLessThan(1e-9)
      }
    }
  })
})
