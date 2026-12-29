import { watch, type Ref } from 'vue'
import * as THREE from 'three'
import type { ActiveSatellite } from '../types'
import { generateLaunchTrackPoints, generateOrbitPoints } from '../utils/orbitGeometry'
import { getCachedGeometry } from './useGeometryCache'

// Decom colors (gradient from normal to red)
const DECOM_END_COLOR = new THREE.Color(0xff4444)
const _tempColor = new THREE.Color() // Reused for color lerping

function getCachedMaterial(colorHex: string, opacity: number = 1): THREE.LineBasicMaterial {
  return new THREE.LineBasicMaterial({
    color: colorHex,
    transparent: true,
    opacity: opacity
  })
}

export function useOrbits(
  orbitGroup: Ref<THREE.Group | null>,
  orbitingSatellites: Ref<ActiveSatellite[]>,
  launchingSatellites: Ref<ActiveSatellite[]>,
  _decommissioningSatellites: Ref<ActiveSatellite[]>,
  _latLngToVector3: (lat: number, lng: number, altitude?: number) => THREE.Vector3
) {
  // Track created objects by satellite ID for efficient updates
  const orbitLines = new Map<string, THREE.Line>()
  const launchLines = new Map<string, THREE.Line>()

  // Create or update orbit line for a satellite
  function updateOrbitLine(satellite: ActiveSatellite) {
    const { orbitLinesGroup: group } = getOrCreateGroups()
    if (!group) return

    let line = orbitLines.get(satellite.jcat)

    if (!line) {
      // Try to use precomputed geometry from worker cache
      const cached = getCachedGeometry(satellite.jcat)
      const positions = cached?.orbitPositions ?? generateOrbitPoints(satellite)
      const totalPoints = cached?.totalOrbitPoints ?? positions.length / 3

      const geometry = new THREE.BufferGeometry()
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))

      const material = getCachedMaterial(satellite.owner_color, 0.7)

      line = new THREE.Line(geometry, material)
      line.userData.satelliteId = satellite.jcat
      line.userData.totalPoints = totalPoints
      orbitLines.set(satellite.jcat, line)
      group.add(line)
    }

    const totalPoints = line.userData.totalPoints
    const revealCount = Math.ceil(satellite.orbitProgress * totalPoints)
    line.geometry.setDrawRange(0, Math.max(2, revealCount))

    // Update opacity based on state
    const material = line.material as THREE.LineBasicMaterial
    if (satellite.state === 'decommissioning') {
      material.opacity = (1 - satellite.decomProgress) * 0.7
      // Reuse _tempColor to avoid per-frame allocation
      _tempColor.set(satellite.owner_color)
      material.color.lerpColors(_tempColor, DECOM_END_COLOR, satellite.decomProgress)
    } else {
      material.opacity = 0.7
      material.color.set(satellite.owner_color)
    }
  }

  // Create or update launch line for a satellite
  function updateLaunchLine(satellite: ActiveSatellite) {
    const { launchLinesGroup: group } = getOrCreateGroups()
    if (!group) return

    let line = launchLines.get(satellite.jcat)

    if (!line) {
      // Try to use precomputed geometry from worker cache
      const cached = getCachedGeometry(satellite.jcat)
      const positions = cached?.launchPositions ?? generateLaunchTrackPoints(satellite, 1.0)
      const totalPoints = cached?.totalLaunchPoints ?? positions.length / 3

      const geometry = new THREE.BufferGeometry()
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
      geometry.userData = { totalPoints }

      const material = getCachedMaterial(satellite.owner_color, 1)

      line = new THREE.Line(geometry, material)
      line.userData.satelliteId = satellite.jcat
      launchLines.set(satellite.jcat, line)
      group.add(line)
    }

    const totalPoints = line.geometry.userData.totalPoints
    const revealCount = Math.ceil(satellite.launchProgress * totalPoints)
    line.geometry.setDrawRange(0, Math.max(2, revealCount))

    const material = line.material as THREE.LineBasicMaterial
    material.opacity = satellite.launchOpacity
  }

  // Separate child groups for orbits and launches (enables O(n) clear instead of O(n²) remove)
  let orbitLinesGroup: THREE.Group | null = null
  let launchLinesGroup: THREE.Group | null = null

  function getOrCreateGroups() {
    if (!orbitGroup.value) return { orbitLinesGroup: null, launchLinesGroup: null }

    if (!orbitLinesGroup) {
      orbitLinesGroup = new THREE.Group()
      orbitLinesGroup.name = 'orbitLines'
      orbitGroup.value.add(orbitLinesGroup)
    }
    if (!launchLinesGroup) {
      launchLinesGroup = new THREE.Group()
      launchLinesGroup.name = 'launchLines'
      orbitGroup.value.add(launchLinesGroup)
    }
    return { orbitLinesGroup, launchLinesGroup }
  }

  // Remove objects for satellites no longer in view
  function cleanupRemovedSatellites(
    currentIds: Set<string>,
    objectMap: Map<string, THREE.Line>,
    targetGroup: THREE.Group | null
  ) {
    if (!targetGroup) return

    // Count how many we need to remove
    let removeCount = 0
    for (const id of objectMap.keys()) {
      if (!currentIds.has(id)) removeCount++
    }

    // If removing more than half, it's faster to clear and re-add keepers
    // This avoids O(n²) from repeated indexOf + splice in remove()
    if (removeCount > objectMap.size / 2) {
      const keepLines: THREE.Line[] = []
      for (const [id, line] of objectMap) {
        if (currentIds.has(id)) {
          keepLines.push(line)
        } else {
          line.geometry.dispose()
          ;(line.material as THREE.Material).dispose()
          objectMap.delete(id)
        }
      }
      // Clear this group's children, then re-add keepers
      targetGroup.clear()
      for (const line of keepLines) {
        targetGroup.add(line)
      }
    } else {
      // Removing few objects - individual removal is fine
      for (const [id, line] of objectMap) {
        if (!currentIds.has(id)) {
          targetGroup.remove(line)
          line.geometry.dispose()
          ;(line.material as THREE.Material).dispose()
          objectMap.delete(id)
        }
      }
    }
  }

  // Watch for changes in satellites and update Three.js objects
  watch(
    [orbitingSatellites, orbitGroup],
    ([satellites, group]) => {
      if (!group) return

      const currentIds = new Set(satellites.map(s => s.jcat))

      // Update or create orbit lines
      for (const satellite of satellites) {
        updateOrbitLine(satellite)
      }

      // Clean up removed satellites
      cleanupRemovedSatellites(currentIds, orbitLines, orbitLinesGroup)
    },
    { deep: false }
  )

  watch(
    [launchingSatellites, orbitGroup],
    ([satellites, group]) => {
      if (!group) return

      const currentIds = new Set(satellites.map(s => s.jcat))

      // Update or create launch lines
      for (const satellite of satellites) {
        updateLaunchLine(satellite)
      }

      // Clean up completed launches
      cleanupRemovedSatellites(currentIds, launchLines, launchLinesGroup)
    },
    { deep: false }
  )

  // Cleanup function
  function cleanup() {
    // Clear child groups - O(n) instead of O(n²)
    orbitLinesGroup?.clear()
    launchLinesGroup?.clear()

    // Clear parent group (removes the child groups too)
    orbitGroup.value?.clear()

    // Dispose GPU resources for all tracked lines
    for (const line of orbitLines.values()) {
      line.geometry.dispose()
      ;(line.material as THREE.Material).dispose()
    }
    for (const line of launchLines.values()) {
      line.geometry.dispose()
      ;(line.material as THREE.Material).dispose()
    }

    orbitLines.clear()
    launchLines.clear()

    // Reset group references
    orbitLinesGroup = null
    launchLinesGroup = null
  }

  return {
    cleanup,
    orbitLines,
    launchLines
  }
}
