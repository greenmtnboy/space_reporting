/**
 * Web Worker for precomputing satellite orbit and launch track geometry.
 *
 * Delegates all orbital math to the shared pure-TS `orbitGeometry.ts` module
 * and transfers Float32Array buffers back via Transferable (zero-copy).
 */

import {
  generateLaunchTrackPoints,
  generateOrbitPoints,
  type OrbitSatelliteInput
} from '../utils/orbitGeometry'

export type SatelliteInput = OrbitSatelliteInput

interface GeometryResult {
  jcat: string
  orbitPositions: Float32Array
  launchPositions: Float32Array
  totalOrbitPoints: number
  totalLaunchPoints: number
}

export interface GeometryWorkerRequest {
  type: 'compute'
  satellites: SatelliteInput[]
}

export interface GeometryWorkerProgress {
  type: 'progress'
  completed: number
  total: number
}

export interface GeometryWorkerComplete {
  type: 'complete'
  results: GeometryResult[]
  transferList: ArrayBuffer[]
}

export type GeometryWorkerResponse = GeometryWorkerProgress | GeometryWorkerComplete

self.onmessage = function(e: MessageEvent<GeometryWorkerRequest>) {
  const { type, satellites } = e.data

  if (type !== 'compute') return

  const results: GeometryResult[] = []
  const transferList: ArrayBuffer[] = []
  const total = satellites.length
  const progressInterval = Math.max(1, Math.floor(total / 20))

  for (let i = 0; i < total; i++) {
    const satellite = satellites[i]

    const orbitPositions = generateOrbitPoints(satellite)
    const launchPositions = generateLaunchTrackPoints(satellite, 1.0)

    results.push({
      jcat: satellite.jcat,
      orbitPositions,
      launchPositions,
      totalOrbitPoints: orbitPositions.length / 3,
      totalLaunchPoints: launchPositions.length / 3
    })

    transferList.push(orbitPositions.buffer as ArrayBuffer)
    transferList.push(launchPositions.buffer as ArrayBuffer)

    if ((i + 1) % progressInterval === 0 || i === total - 1) {
      const progress: GeometryWorkerProgress = {
        type: 'progress',
        completed: i + 1,
        total
      }
      self.postMessage(progress)
    }
  }

  const response: GeometryWorkerComplete = {
    type: 'complete',
    results,
    transferList
  }

  ;(self as unknown as Worker).postMessage(response, transferList)
}
