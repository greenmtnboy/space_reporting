<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  useCosmicData,
  type CosmicBody,
  type HistoricEvent,
} from '../composables/useCosmicData'
import {
  getCachedPlate,
  getEventFrameState,
  renderEventFrame,
  type EventFrameState,
} from '../utils/eventAnimations'

const route = useRoute()
const router = useRouter()
const { loading, error, bodies, bodyBySlug, events, eventById, loadAllCosmicData } = useCosmicData()

// --- Constants & deterministic starfield (matching CosmicBackdrop aesthetic) ---
const SUN_ALIGN_DELTA = -0.32
const SUN_PLATE_URL =
  'https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/planets/plates/sun.webp'
const ICONIC_SLUGS = [
  'saturn',
  'earth',
  'mars',
  'luna',
  'jupiter',
  'europa',
  'titan',
  'phobos',
  '67p-churyumov-gerasimenko',
  '9p-tempel-1',
  'bennu',
  'ryugu',
  'didymos',
  'pluto',
  'ceres',
  'sun',
]

const ATMO_GLOW: Record<string, string> = {
  earth: '#38bdf8',
  mars: '#ea8c55',
  venus: '#eab308',
  titan: '#d99b43',
  jupiter: '#d4a373',
  saturn: '#e6c280',
  uranus: '#7dd3fc',
  neptune: '#60a5fa',
  sun: '#fde68a',
}

interface Star {
  x: number
  y: number
  r: number
  color: string
  alpha: number
  depth: number
  phase: number
  speed: number
}

interface CompanionOrbit {
  slug: string
  name: string
  plateUrl: string | null
  size: number
  orbitRadius: number
  angle: number
  speed: number
  tilt: number
  flatten: number
  kind: 'moon' | 'beacon'
  screenX: number
  screenY: number
}

function mulberry32(seed: number) {
  let a = seed >>> 0
  return () => {
    a |= 0
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function hashSlug(str: string): number {
  let h = 2166136261
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

const STAR_COLORS = ['#ffffff', '#f3f6fc', '#dce8fb', '#fff3de', '#ffffff', '#e6edf7']
const STARS: Star[] = (() => {
  const rand = mulberry32(20151214)
  const list: Star[] = []
  for (let i = 0; i < 260; i++) {
    const tier = i % 12 === 0 ? 3 : i % 4 === 0 ? 2 : i % 2 === 0 ? 1 : 0
    const depth = tier === 3 ? 0.34 : tier === 2 ? 0.16 : tier === 1 ? 0.08 : 0.03
    const mag = rand()
    const r =
      tier === 3
        ? 0.95 + mag * 0.6
        : tier === 2
          ? 0.65 + mag * 0.45
          : tier === 1
            ? 0.48 + mag * 0.35
            : 0.32 + mag * 0.28
    list.push({
      x: rand(),
      y: rand(),
      r,
      color: STAR_COLORS[Math.floor(rand() * STAR_COLORS.length)],
      alpha: 0.16 + Math.pow(mag, 1.45) * 0.82,
      depth,
      phase: rand() * Math.PI * 2,
      speed: i % 5 === 0 ? 0.45 + rand() * 0.8 : 0,
    })
  }
  return list
})()

// --- UI state ---
const canvasRef = ref<HTMLCanvasElement | null>(null)
const searchInputRef = ref<HTMLInputElement | null>(null)
const activeSlug = ref<string>('saturn')
const searchQuery = ref('')
const activeTab = ref<'iconic' | 'planets' | 'moons' | 'visited' | 'comets' | 'asteroids' | 'spacecraft' | 'events'>('iconic')
const navOpen = ref(true)
const hudVisible = ref(true)
const autoTour = ref(false)
const hoveredCompanion = ref<string | null>(null)

// Event theater playback state
const activeEvent = ref<HistoricEvent | null>(null)
const eventPlaying = ref(true)
const eventSpeed = ref(1)
const eventProgress = ref(0)
const eventFrameState = ref<EventFrameState | null>(null)
const eventDurationMs = 12500

// Interactive camera state
const cam = {
  panX: 0,
  panY: 0,
  zoom: 1,
  targetPanX: 0,
  targetPanY: 0,
  targetZoom: 1,
  starX: 0,
  starY: 0,
  swooping: false,
  swoopProgress: 1,
  swoopDirX: 1,
  swoopDirY: -0.25,
  prevBody: null as CosmicBody | null,
  dragging: false,
  dragStartX: 0,
  dragStartY: 0,
  dragOrigPanX: 0,
  dragOrigPanY: 0,
  dragMoved: false,
}

let companions: CompanionOrbit[] = []
let rafId = 0
let lastTs = 0
let simTime = 0
let tourTimer = 0
let tourIndex = 0

const currentBody = computed<CosmicBody | null>(() => {
  return bodyBySlug.value.get(activeSlug.value) || bodyBySlug.value.get('saturn') || bodies.value[0] || null
})

const eventsForCurrentBody = computed<HistoricEvent[]>(() => {
  const slug = currentBody.value?.slug
  if (!slug) return []
  return events.value.filter((ev) => ev.bodySlug === slug && ev.hasAnimation).slice(0, 30)
})

const filteredDestinations = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()

  if (activeTab.value === 'events') {
    const animated = events.value.filter((ev) => ev.hasAnimation)
    if (!q) return animated.slice(0, 45)
    return animated
      .filter(
        (ev) =>
          ev.title.toLowerCase().includes(q) ||
          ev.bodyName.toLowerCase().includes(q) ||
          (ev.owner || '').toLowerCase().includes(q) ||
          ev.date.includes(q)
      )
      .slice(0, 45)
  }

  let list = bodies.value
  if (q) {
    return list
      .filter(
        (b) =>
          b.name.toLowerCase().includes(q) ||
          b.slug.toLowerCase().includes(q) ||
          (b.altName || '').toLowerCase().includes(q) ||
          b.category.toLowerCase().includes(q)
      )
      .slice(0, 50)
  }

  switch (activeTab.value) {
    case 'iconic':
      return ICONIC_SLUGS.map((s) => bodyBySlug.value.get(s)).filter(Boolean) as CosmicBody[]
    case 'planets':
      return list.filter((b) => b.worldType === 'P' || b.worldType === '*' || b.category === 'Dwarf Planet / Major World')
    case 'moons':
      return list.filter((b) => b.category === 'Moon').slice(0, 60)
    case 'visited':
      return list
        .filter((b) => b.landerCount > 0)
        .sort((a, b) => b.landerCount - a.landerCount)
    case 'comets':
      return list.filter((b) => b.category === 'Comet').slice(0, 60)
    case 'asteroids':
      return list.filter((b) => b.category === 'Asteroid').slice(0, 60)
    case 'spacecraft':
      return list.filter((b) => b.kind === 'spacecraft').slice(0, 60)
    default:
      return list.slice(0, 50)
  }
})

function buildCompanions(body: CosmicBody | null): CompanionOrbit[] {
  if (!body) return []
  const list: CompanionOrbit[] = []
  const rand = mulberry32(hashSlug(body.slug) ^ 0x45d9f3b)
  const baseR = body.hasRings ? 245 : 185

  // Real catalogued moons
  const moons = body.moons.slice(0, 7)
  moons.forEach((m, i) => {
    const moonBody = m.slug ? bodyBySlug.value.get(m.slug) : null
    list.push({
      slug: m.slug || m.name.toLowerCase(),
      name: m.name,
      plateUrl: moonBody?.plateUrl || null,
      size: Math.max(12, Math.min(26, 12 + (m.radius_km ? Math.log10(m.radius_km + 1) * 3.8 : 4))),
      orbitRadius: baseR + i * 38,
      angle: rand() * Math.PI * 2,
      speed: (0.045 / (1 + i * 0.45)) * (i % 2 === 0 ? 1 : -0.85),
      tilt: -0.18 + (i % 3) * 0.04,
      flatten: 0.34 + (i % 2) * 0.06,
      kind: 'moon',
      screenX: 0,
      screenY: 0,
    })
  })

  // Orbital beacons for spacecraft/landers around this world
  const relatedEvents = events.value.filter((ev) => ev.bodySlug === body.slug && ev.kind !== 'book').slice(0, 4)
  relatedEvents.forEach((ev, i) => {
    list.push({
      slug: `event:${ev.id}`,
      name: ev.title.split('—')[0].trim(),
      plateUrl: ev.craftPlateUrl,
      size: ev.craftPlateUrl ? 20 : 8,
      orbitRadius: baseR - 25 + (moons.length + i) * 24,
      angle: rand() * Math.PI * 2,
      speed: 0.09 + i * 0.025,
      tilt: 0.24 - i * 0.15,
      flatten: 0.48,
      kind: 'beacon',
      screenX: 0,
      screenY: 0,
    })
  })

  return list
}

function travelToBody(slug: string, options: { keepEvent?: boolean; syncUrl?: boolean } = {}) {
  const next = bodyBySlug.value.get(slug)
  if (!next) return

  if (!options.keepEvent) {
    activeEvent.value = null
  }
  if (activeSlug.value !== slug) {
    cam.prevBody = currentBody.value
    const dirAngle = ((hashSlug(slug) % 360) * Math.PI) / 180
    cam.swoopDirX = Math.cos(dirAngle)
    cam.swoopDirY = Math.sin(dirAngle) * 0.45
    cam.swooping = true
    cam.swoopProgress = 0
  }
  activeSlug.value = slug
  cam.targetPanX = 0
  cam.targetPanY = 0
  cam.targetZoom = 1
  companions = buildCompanions(next)
  tourTimer = 0

  if (options.syncUrl !== false) {
    router.replace({
      query: options.keepEvent && activeEvent.value ? { event: activeEvent.value.id } : { body: slug },
    })
  }
}

function playEvent(ev: HistoricEvent, syncUrl = true) {
  autoTour.value = false
  activeEvent.value = ev
  eventPlaying.value = true
  eventProgress.value = 0
  eventFrameState.value = getEventFrameState(
    ev.animationProfile,
    0,
    ev.orbitRegime || null,
    ev.vehicle || null
  )
  if (ev.bodySlug && bodyBySlug.value.has(ev.bodySlug)) {
    travelToBody(ev.bodySlug, { keepEvent: true, syncUrl: false })
  }
  if (syncUrl) {
    router.replace({ query: { event: ev.id } })
  }
}

function exitEvent() {
  activeEvent.value = null
  router.replace({ query: { body: activeSlug.value } })
}

function stepBodyEvent(delta: number) {
  if (!activeEvent.value) return
  const list = eventsForCurrentBody.value
  if (list.length < 2) return
  const idx = list.findIndex((e) => e.id === activeEvent.value?.id)
  if (idx < 0) return
  const next = list[(idx + delta + list.length) % list.length]
  playEvent(next)
}

function cycleEventSpeed() {
  const speeds = [0.5, 1, 2, 4]
  const next = speeds[(speeds.indexOf(eventSpeed.value) + 1) % speeds.length]
  eventSpeed.value = next
}

function seekEvent(e: MouseEvent) {
  const el = e.currentTarget as HTMLElement
  const rect = el.getBoundingClientRect()
  eventProgress.value = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
}

function resetCamera() {
  cam.targetPanX = 0
  cam.targetPanY = 0
  cam.targetZoom = 1
}

function openBodyTimeline(slug: string) {
  router.push({ name: 'timeline', query: { body: slug } })
}

function compendiumLink(path: string): string {
  if (typeof window !== 'undefined' && window.location.hostname.endsWith('compendium.space')) {
    return path
  }
  return `https://compendium.space${path}`
}

// --- Canvas Rendering Loop ---
function easeInOutQuint(x: number): number {
  return x < 0.5 ? 16 * x * x * x * x * x : 1 - Math.pow(-2 * x + 2, 5) / 2
}

function drawProceduralPlanet(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  r: number,
  body: CosmicBody
) {
  const atmo = ATMO_GLOW[body.slug] || null
  const isIrregular = body.category === 'Comet' || body.category === 'Asteroid'
  const seed = hashSlug(body.slug)

  if (atmo) {
    const outerMult = body.isStar ? 1.85 : 1.32
    const halo = ctx.createRadialGradient(cx, cy, r * 0.78, cx, cy, r * outerMult)
    halo.addColorStop(0, body.isStar ? 'rgba(255, 244, 194, 0.65)' : `${atmo}4a`)
    halo.addColorStop(0.45, body.isStar ? 'rgba(251, 191, 36, 0.24)' : `${atmo}18`)
    halo.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = halo
    ctx.beginPath()
    ctx.arc(cx, cy, r * outerMult, 0, Math.PI * 2)
    ctx.fill()
  }

  const plate = getCachedPlate(body.plateUrl)
  if (plate) {
    ctx.save()
    ctx.translate(cx, cy)
    if (!body.isStar && body.kind !== 'spacecraft') {
      ctx.rotate(SUN_ALIGN_DELTA)
      ctx.scale(-1, 1)
    }
    const drawSize = body.hasRings ? r * 3.2 : body.kind === 'spacecraft' ? r * 2.2 : r * 2.08
    ctx.drawImage(plate, -drawSize / 2, -drawSize / 2, drawSize, drawSize)
    ctx.restore()
    return
  }

  // Crisp sunlit fallback sphere / asteroid silhouette
  ctx.save()
  ctx.translate(cx, cy)
  ctx.beginPath()
  if (isIrregular) {
    const rand = mulberry32(seed)
    const steps = 32
    for (let i = 0; i <= steps; i++) {
      const a = (i / steps) * Math.PI * 2
      const wobble = 0.78 + 0.22 * Math.sin(a * 2 + seed) + (rand() - 0.5) * 0.08
      const px = Math.cos(a) * r * wobble * 1.12
      const py = Math.sin(a) * r * wobble * 0.86
      if (i === 0) ctx.moveTo(px, py)
      else ctx.lineTo(px, py)
    }
    ctx.closePath()
  } else {
    ctx.arc(0, 0, r, 0, Math.PI * 2)
  }
  const grad = ctx.createRadialGradient(r * 0.38, -r * 0.38, r * 0.08, 0, 0, r * 1.15)
  grad.addColorStop(0, atmo ? '#f8fafc' : '#e2e8f0')
  grad.addColorStop(0.35, atmo || (body.category === 'Comet' ? '#7dd3fc' : '#64748b'))
  grad.addColorStop(0.82, '#1e293b')
  grad.addColorStop(1, '#04060d')
  ctx.fillStyle = grad
  ctx.fill()
  ctx.strokeStyle = 'rgba(226, 232, 240, 0.25)'
  ctx.lineWidth = 1
  ctx.stroke()
  ctx.restore()
}

function renderFrame(dt: number) {
  const canvas = canvasRef.value
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  if (rect.width < 10 || rect.height < 10) return

  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  const w = rect.width
  const h = rect.height
  const targetW = Math.round(w * dpr)
  const targetH = Math.round(h * dpr)
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW
    canvas.height = targetH
  }
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  // Smooth camera damping
  const damp = 1 - Math.exp(-dt * 0.008)
  cam.panX += (cam.targetPanX - cam.panX) * damp
  cam.panY += (cam.targetPanY - cam.panY) * damp
  cam.zoom += (cam.targetZoom - cam.zoom) * damp

  // Swoop travel progression
  let swoopVel = 0
  if (cam.swooping) {
    const prev = easeInOutQuint(cam.swoopProgress)
    cam.swoopProgress = Math.min(1, cam.swoopProgress + dt / 1700)
    const curr = easeInOutQuint(cam.swoopProgress)
    swoopVel = (curr - prev) * 180
    cam.starX -= cam.swoopDirX * swoopVel * 48
    cam.starY -= cam.swoopDirY * swoopVel * 48
    if (cam.swoopProgress >= 1) {
      cam.swooping = false
      cam.prevBody = null
    }
  } else {
    cam.starX -= dt * 0.004
  }

  // Deep obsidian space background
  const bg = ctx.createRadialGradient(w * 0.85, h * 0.12, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.95)
  bg.addColorStop(0, '#091124')
  bg.addColorStop(0.45, '#040712')
  bg.addColorStop(1, '#020308')
  ctx.fillStyle = bg
  ctx.fillRect(0, 0, w, h)

  // Distant upper-right solar radiance + textured Sun disc (hidden when visiting the Sun directly)
  const sunX = w * 0.91
  const sunY = h * 0.09
  const sunGlow = ctx.createRadialGradient(sunX, sunY, 2, sunX, sunY, Math.max(w, h) * 0.42)
  sunGlow.addColorStop(0, 'rgba(255, 248, 224, 0.28)')
  sunGlow.addColorStop(0.18, 'rgba(253, 224, 71, 0.08)')
  sunGlow.addColorStop(1, 'rgba(0, 0, 0, 0)')
  ctx.fillStyle = sunGlow
  ctx.fillRect(0, 0, w, h)

  if (currentBody.value?.slug !== 'sun' && !activeEvent.value) {
    const sunPlate = getCachedPlate(SUN_PLATE_URL)
    if (sunPlate) {
      ctx.save()
      ctx.globalAlpha = 0.85
      ctx.drawImage(sunPlate, sunX - 24, sunY - 24, 48, 48)
      ctx.restore()
    }
  }

  // Parallax starfield (stretches into warp streaks during interplanetary swoops!)
  const streakLen = Math.min(48, swoopVel * 14)
  for (const s of STARS) {
    const sx = (((s.x * w + (cam.starX + cam.panX) * s.depth) % w) + w) % w
    const sy = (((s.y * h + (cam.starY + cam.panY) * s.depth) % h) + h) % h
    const twinkle = s.speed > 0 ? 0.65 + 0.35 * Math.sin(simTime * s.speed + s.phase) : 1
    ctx.globalAlpha = s.alpha * twinkle
    if (streakLen > 2.2) {
      ctx.strokeStyle = s.color
      ctx.lineWidth = s.r * 1.15
      ctx.beginPath()
      ctx.moveTo(sx, sy)
      ctx.lineTo(sx + cam.swoopDirX * streakLen * s.depth * 2.5, sy + cam.swoopDirY * streakLen * s.depth * 2.5)
      ctx.stroke()
    } else {
      ctx.fillStyle = s.color
      ctx.beginPath()
      ctx.arc(sx, sy, s.r, 0, Math.PI * 2)
      ctx.fill()
    }
  }
  ctx.globalAlpha = 1

  // If Event Theater is active and swoop has completed, render real-time event animation!
  if (activeEvent.value && !cam.swooping) {
    if (eventPlaying.value) {
      eventProgress.value = (eventProgress.value + (dt * eventSpeed.value) / eventDurationMs) % 1
    }
    eventFrameState.value = renderEventFrame(ctx, w, h, activeEvent.value, eventProgress.value, {
      transparentBg: true,
      compact: false,
    })
    return
  }

  // Otherwise render the active cosmic body & its live orbiting companions
  const body = currentBody.value
  if (!body) return

  const centerX = w * 0.54 + cam.panX
  const centerY = h * 0.5 + cam.panY
  const baseRadius = Math.min(w, h) * (body.hasRings ? 0.165 : 0.21) * cam.zoom

  // Swoop slide-out / slide-in transition
  const e = cam.swooping ? easeInOutQuint(cam.swoopProgress) : 1
  if (cam.swooping && cam.prevBody && e < 0.55) {
    const outT = e / 0.55
    const ox = centerX - cam.swoopDirX * outT * w * 0.9
    const oy = centerY - cam.swoopDirY * outT * h * 0.9
    ctx.save()
    ctx.globalAlpha = 1 - outT
    drawProceduralPlanet(ctx, ox, oy, baseRadius * (1 - outT * 0.3), cam.prevBody)
    ctx.restore()
  }

  const inT = cam.swooping ? Math.max(0, (e - 0.35) / 0.65) : 1
  if (inT <= 0.01) return

  const bx = centerX + cam.swoopDirX * (1 - inT) * w * 0.85
  const by = centerY + cam.swoopDirY * (1 - inT) * h * 0.85
  const r = baseRadius * (0.45 + 0.55 * inT)

  ctx.save()
  ctx.globalAlpha = Math.min(1, inT * 1.2)

  // Compute companion positions and split back/front for authentic 3D depth sorting
  const backComp: CompanionOrbit[] = []
  const frontComp: CompanionOrbit[] = []
  for (const c of companions) {
    c.angle += c.speed * (dt / 1000)
    const rx = c.orbitRadius * cam.zoom * (0.45 + 0.55 * inT)
    const ry = rx * c.flatten
    const lx = Math.cos(c.angle) * rx
    const ly = Math.sin(c.angle) * ry
    const cosT = Math.cos(c.tilt)
    const sinT = Math.sin(c.tilt)
    c.screenX = bx + lx * cosT - ly * sinT
    c.screenY = by + lx * sinT + ly * cosT

    // Subtle orbit hairline
    ctx.save()
    ctx.translate(bx, by)
    ctx.rotate(c.tilt)
    ctx.strokeStyle = c.kind === 'moon' ? 'rgba(148, 163, 184, 0.14)' : 'rgba(56, 189, 248, 0.16)'
    ctx.lineWidth = 0.85
    ctx.beginPath()
    ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2)
    ctx.stroke()
    ctx.restore()

    if (Math.sin(c.angle) < 0) backComp.push(c)
    else frontComp.push(c)
  }

  const drawCompanion = (c: CompanionOrbit) => {
    const isHover = hoveredCompanion.value === c.slug
    const sz = c.size * Math.min(1.4, Math.max(0.75, cam.zoom))
    const cPlate = getCachedPlate(c.plateUrl)
    if (cPlate) {
      ctx.save()
      ctx.translate(c.screenX, c.screenY)
      if (c.kind === 'moon') {
        ctx.rotate(SUN_ALIGN_DELTA)
        ctx.scale(-1, 1)
      }
      ctx.drawImage(cPlate, -sz, -sz, sz * 2, sz * 2)
      ctx.restore()
    } else if (c.kind === 'moon') {
      const mg = ctx.createRadialGradient(c.screenX + sz * 0.3, c.screenY - sz * 0.3, 1, c.screenX, c.screenY, sz)
      mg.addColorStop(0, '#e2e8f0')
      mg.addColorStop(0.5, '#64748b')
      mg.addColorStop(1, '#0f172a')
      ctx.fillStyle = mg
      ctx.beginPath()
      ctx.arc(c.screenX, c.screenY, sz * 0.65, 0, Math.PI * 2)
      ctx.fill()
    } else {
      ctx.fillStyle = '#38bdf8'
      ctx.beginPath()
      ctx.arc(c.screenX, c.screenY, isHover ? 4.5 : 3, 0, Math.PI * 2)
      ctx.fill()
      ctx.strokeStyle = 'rgba(56, 189, 248, 0.55)'
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.arc(c.screenX, c.screenY, isHover ? 11 : 7, 0, Math.PI * 2)
      ctx.stroke()
    }

    // Crisp micro-label
    ctx.font = '10px "SF Mono", "JetBrains Mono", Consolas, monospace'
    ctx.fillStyle = isHover ? '#f8fafc' : 'rgba(203, 213, 225, 0.72)'
    ctx.fillText(c.name.toUpperCase(), c.screenX + sz + 6, c.screenY + 3)
  }

  backComp.forEach(drawCompanion)
  drawProceduralPlanet(ctx, bx, by, r, body)
  frontComp.forEach(drawCompanion)

  ctx.restore()
}

function tick(ts: number) {
  if (!lastTs) lastTs = ts
  const dt = Math.min(ts - lastTs, 64)
  lastTs = ts
  simTime += dt / 1000

  if (autoTour.value && !activeEvent.value && !cam.dragging) {
    tourTimer += dt
    if (tourTimer > 11500) {
      tourTimer = 0
      tourIndex = (tourIndex + 1) % ICONIC_SLUGS.length
      const nextSlug = ICONIC_SLUGS[tourIndex]
      if (bodyBySlug.value.has(nextSlug)) {
        travelToBody(nextSlug)
      }
    }
  }

  renderFrame(dt)
  rafId = requestAnimationFrame(tick)
}

// --- Pointer & Keyboard Interactions ---
function onPointerDown(e: PointerEvent) {
  if (activeEvent.value) return
  cam.dragging = true
  cam.dragMoved = false
  cam.dragStartX = e.clientX
  cam.dragStartY = e.clientY
  cam.dragOrigPanX = cam.targetPanX
  cam.dragOrigPanY = cam.targetPanY
  autoTour.value = false
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
}

function onPointerMove(e: PointerEvent) {
  const canvas = canvasRef.value
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  const mx = e.clientX - rect.left
  const my = e.clientY - rect.top

  if (cam.dragging) {
    const dx = e.clientX - cam.dragStartX
    const dy = e.clientY - cam.dragStartY
    if (Math.hypot(dx, dy) > 4) cam.dragMoved = true
    cam.targetPanX = cam.dragOrigPanX + dx
    cam.targetPanY = cam.dragOrigPanY + dy
    return
  }

  if (!activeEvent.value) {
    let found: string | null = null
    for (const c of companions) {
      if (Math.hypot(mx - c.screenX, my - c.screenY) < Math.max(18, c.size + 6)) {
        found = c.slug
        break
      }
    }
    hoveredCompanion.value = found
  } else {
    hoveredCompanion.value = null
  }
}

function onPointerUp(e: PointerEvent) {
  if (!cam.dragging) return
  cam.dragging = false
  try {
    ;(e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId)
  } catch {
    // ignore
  }
  if (!cam.dragMoved && hoveredCompanion.value) {
    const slug = hoveredCompanion.value
    if (slug.startsWith('event:')) {
      const ev = eventById.value.get(slug.slice(6))
      if (ev) playEvent(ev)
    } else if (bodyBySlug.value.has(slug)) {
      travelToBody(slug)
    }
  }
}

function onWheel(e: WheelEvent) {
  if (activeEvent.value) return
  e.preventDefault()
  autoTour.value = false
  const factor = e.deltaY > 0 ? 0.9 : 1.11
  cam.targetZoom = Math.max(0.45, Math.min(2.8, cam.targetZoom * factor))
}

function onKeyDown(e: KeyboardEvent) {
  const target = e.target as HTMLElement | null
  const inInput = target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')
  if (e.key === '/' && !inInput) {
    e.preventDefault()
    navOpen.value = true
    hudVisible.value = true
    setTimeout(() => searchInputRef.value?.focus(), 20)
  } else if (e.key === 'Escape') {
    if (activeEvent.value) exitEvent()
    else if (inInput) (target as HTMLElement).blur()
  } else if (e.key === ' ' && !inInput && activeEvent.value) {
    e.preventDefault()
    eventPlaying.value = !eventPlaying.value
  } else if ((e.key === 'h' || e.key === 'H') && !inInput) {
    hudVisible.value = !hudVisible.value
  }
}

function syncFromRoute() {
  const evId = typeof route.query.event === 'string' ? route.query.event : null
  const bSlug = typeof route.query.body === 'string' ? route.query.body : null

  if (evId && eventById.value.has(evId)) {
    const ev = eventById.value.get(evId)!
    if (activeEvent.value?.id !== ev.id) {
      playEvent(ev, false)
    }
    return
  }

  if (bSlug && bodyBySlug.value.has(bSlug)) {
    activeEvent.value = null
    travelToBody(bSlug, { syncUrl: false })
    return
  }

  if (currentBody.value && companions.length === 0) {
    companions = buildCompanions(currentBody.value)
  }
}

watch(
  () => [route.query.body, route.query.event],
  () => {
    if (bodies.value.length) syncFromRoute()
  }
)

onMounted(async () => {
  window.addEventListener('keydown', onKeyDown)
  rafId = requestAnimationFrame(tick)
  await loadAllCosmicData()
  syncFromRoute()
  if (!companions.length && currentBody.value) {
    companions = buildCompanions(currentBody.value)
  }
})

onUnmounted(() => {
  cancelAnimationFrame(rafId)
  window.removeEventListener('keydown', onKeyDown)
})
</script>

<template>
  <div class="cosmos-view" data-testid="cosmos-view">
    <canvas
      ref="canvasRef"
      class="cosmos-canvas"
      :class="{ 'is-pointer': Boolean(hoveredCompanion), 'is-grabbing': cam.dragging }"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @wheel="onWheel"
      @dblclick="resetCamera"
    />

    <!-- Top-right quick utility bar (always reachable) -->
    <div class="cosmos-top-bar">
      <button
        v-if="!activeEvent"
        type="button"
        class="hud-chip"
        :class="{ active: autoTour }"
        title="Auto-tour iconic Solar System destinations"
        @click="autoTour = !autoTour"
      >
        {{ autoTour ? '● Touring' : '○ Auto-Tour' }}
      </button>
      <button
        type="button"
        class="hud-chip"
        title="Switch to Historic Timeline Feed"
        @click="router.push({ name: 'timeline' })"
      >
        Timeline Feed →
      </button>
      <button
        type="button"
        class="hud-chip"
        :title="hudVisible ? 'Hide HUD (H)' : 'Show HUD (H)'"
        @click="hudVisible = !hudVisible"
      >
        {{ hudVisible ? 'Hide HUD' : 'Show HUD' }}
      </button>
    </div>

    <!-- Top-left Destination & Event Navigator -->
    <aside v-if="hudVisible" class="cosmos-navigator" :class="{ collapsed: !navOpen }">
      <div class="nav-header">
        <div>
          <div class="eyebrow">SOLAR SYSTEM VOYAGER</div>
          <div class="nav-sub" v-if="bodies.length">
            {{ bodies.length.toLocaleString() }} objects · {{ events.length.toLocaleString() }} events
          </div>
          <div class="nav-sub" v-else-if="loading">Loading catalog…</div>
          <div class="nav-sub err" v-else-if="error">{{ error }}</div>
        </div>
        <button type="button" class="collapse-btn" @click="navOpen = !navOpen">
          {{ navOpen ? '−' : '+' }}
        </button>
      </div>

      <template v-if="navOpen">
        <div class="search-wrap">
          <input
            ref="searchInputRef"
            v-model="searchQuery"
            type="text"
            class="cosmos-search"
            placeholder="Travel to any world, craft, or event… (/)"
            data-testid="cosmos-search-input"
          />
          <button v-if="searchQuery" type="button" class="clear-x" @click="searchQuery = ''">×</button>
        </div>

        <div class="tab-strip">
          <button
            v-for="tab in ([
              ['iconic', 'Iconic'],
              ['visited', 'Visited'],
              ['planets', 'Planets'],
              ['moons', 'Moons'],
              ['comets', 'Comets'],
              ['asteroids', 'Asteroids'],
              ['spacecraft', 'Craft'],
              ['events', 'Events'],
            ] as const)"
            :key="tab[0]"
            type="button"
            class="tab-pill"
            :class="{ active: activeTab === tab[0] }"
            @click="activeTab = tab[0]"
          >
            {{ tab[1] }}
          </button>
        </div>

        <div class="dest-list">
          <template v-if="activeTab === 'events'">
            <button
              v-for="ev in (filteredDestinations as HistoricEvent[])"
              :key="ev.id"
              type="button"
              class="dest-row"
              :class="{ active: activeEvent?.id === ev.id }"
              @click="playEvent(ev)"
            >
              <span class="dest-kind-dot" :class="`kind-${ev.kind}`" />
              <span class="dest-main">
                <span class="dest-name">{{ ev.title }}</span>
                <span class="dest-meta">{{ ev.date }} · {{ ev.bodyName }}</span>
              </span>
            </button>
          </template>
          <template v-else>
            <button
              v-for="b in (filteredDestinations as CosmicBody[])"
              :key="b.slug"
              type="button"
              class="dest-row"
              :class="{ active: currentBody?.slug === b.slug && !activeEvent }"
              @click="travelToBody(b.slug)"
            >
              <img v-if="b.plateUrl" :src="b.plateUrl" :alt="b.name" class="dest-thumb" loading="lazy" />
              <span v-else class="dest-thumb-placeholder" />
              <span class="dest-main">
                <span class="dest-name">{{ b.name }}</span>
                <span class="dest-meta">
                  {{ b.category }}
                  <template v-if="b.landerCount > 0"> · {{ b.landerCount }} landing{{ b.landerCount === 1 ? '' : 's' }}</template>
                  <template v-if="b.bookCount > 0"> · {{ b.bookCount }} books</template>
                </span>
              </span>
            </button>
          </template>
        </div>
      </template>
    </aside>

    <!-- Bottom-left Selected Object Telemetry & Event Launcher (free explore mode) -->
    <section v-if="hudVisible && currentBody && !activeEvent" class="body-dossier" data-testid="cosmos-dossier">
      <div class="dossier-head">
        <div>
          <div class="eyebrow">{{ currentBody.category.toUpperCase() }}</div>
          <h1 class="dossier-title">{{ currentBody.name }}</h1>
        </div>
        <a
          :href="compendiumLink(currentBody.compendiumPath)"
          target="_blank"
          rel="noopener"
          class="dossier-ext"
        >
          Dossier ↗
        </a>
      </div>

      <p class="dossier-meta">{{ currentBody.metaLine }}</p>

      <div v-if="eventsForCurrentBody.length" class="dossier-section">
        <div class="section-label">WATCH HISTORIC EVENTS IN REALTIME ({{ eventsForCurrentBody.length }})</div>
        <div class="event-chip-row">
          <button
            v-for="ev in eventsForCurrentBody.slice(0, 6)"
            :key="ev.id"
            type="button"
            class="event-launch-chip"
            @click="playEvent(ev)"
          >
            <span class="play-tri">▶</span>
            <span>{{ ev.title.split('—')[0].trim() }}</span>
            <span class="ev-year">{{ ev.year }}</span>
          </button>
        </div>
      </div>

      <div v-if="currentBody.books.length" class="dossier-section">
        <div class="section-label">IN SCIENCE FICTION ({{ currentBody.bookCount }})</div>
        <div class="book-chip-row">
          <a
            v-for="bk in currentBody.books.slice(0, 4)"
            :key="bk.slug"
            :href="compendiumLink(`/books/${bk.slug}.html`)"
            target="_blank"
            rel="noopener"
            class="book-mini-chip"
          >
            {{ bk.title }} <span v-if="bk.pubYear" class="ev-year">{{ bk.pubYear }}</span>
          </a>
        </div>
      </div>

      <div class="dossier-actions">
        <button type="button" class="action-btn" @click="openBodyTimeline(currentBody.slug)">
          Timeline for {{ currentBody.name }} →
        </button>
        <button type="button" class="action-btn ghost" @click="resetCamera">
          Center View
        </button>
      </div>
    </section>

    <!-- Bottom-center Real-Time Event Theater Playback Bar -->
    <section v-if="activeEvent" class="event-theater-bar" data-testid="event-theater">
      <div class="theater-top">
        <div class="theater-title-block">
          <div class="theater-badges">
            <span
              class="theater-phase"
              :style="{
                color: eventFrameState?.accent || '#38bdf8',
                borderColor: `${eventFrameState?.accent || '#38bdf8'}55`,
              }"
            >
              ● {{ eventFrameState?.phase || 'LIVE SIMULATION' }}
            </span>
            <span class="theater-date">{{ activeEvent.date }}</span>
            <span class="theater-world">{{ activeEvent.bodyName }}</span>
          </div>
          <h2 class="theater-title">{{ activeEvent.title }}</h2>
          <p class="theater-summary">{{ activeEvent.summary }}</p>
        </div>

        <button type="button" class="exit-theater-btn" @click="exitEvent">
          ✕ Free Explore
        </button>
      </div>

      <div class="theater-telemetry">
        <span class="theater-sim-tag">{{ eventFrameState?.simBadge || 'ILLUSTRATIVE SIM' }}</span>
        <span>{{ eventFrameState?.missionClock }}</span>
        <span>{{ eventFrameState?.altitudeLabel }}</span>
        <span>{{ eventFrameState?.velocityLabel }}</span>
        <span v-if="eventFrameState?.extraLabel">{{ eventFrameState.extraLabel }}</span>
        <span v-if="activeEvent.owner">{{ activeEvent.owner }}</span>
        <span v-if="activeEvent.site">SITE: {{ activeEvent.site }}</span>
        <span v-if="activeEvent.sourceLabel">SRC: {{ activeEvent.sourceLabel }}</span>
      </div>

      <div class="theater-controls">
        <button
          type="button"
          class="t-btn"
          :title="eventPlaying ? 'Pause (Space)' : 'Play (Space)'"
          @click="eventPlaying = !eventPlaying"
        >
          {{ eventPlaying ? '❚❚' : '▶' }}
        </button>
        <button type="button" class="t-btn" title="Replay from start" @click="eventProgress = 0; eventPlaying = true">
          ↺
        </button>
        <button type="button" class="t-btn speed" title="Playback speed" @click="cycleEventSpeed">
          {{ eventSpeed }}×
        </button>

        <div class="theater-scrubber" @click="seekEvent">
          <div
            class="theater-scrubber-fill"
            :style="{
              width: `${(eventProgress * 100).toFixed(1)}%`,
              backgroundColor: eventFrameState?.accent || '#38bdf8',
            }"
          />
        </div>

        <button
          v-if="eventsForCurrentBody.length > 1"
          type="button"
          class="t-btn"
          title="Previous event on this world"
          @click="stepBodyEvent(-1)"
        >
          ‹
        </button>
        <button
          v-if="eventsForCurrentBody.length > 1"
          type="button"
          class="t-btn"
          title="Next event on this world"
          @click="stepBodyEvent(1)"
        >
          ›
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.cosmos-view {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: #020308;
  user-select: none;
}

.cosmos-canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
  touch-action: none;
}

.cosmos-canvas.is-grabbing {
  cursor: grabbing;
}

.cosmos-canvas.is-pointer {
  cursor: pointer;
}

.cosmos-top-bar {
  position: absolute;
  top: 14px;
  right: 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  z-index: 15;
}

.hud-chip {
  padding: 6px 11px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(6, 10, 22, 0.72);
  color: #cbd5e1;
  font-family: var(--font-mono);
  font-size: 0.68rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  cursor: pointer;
  backdrop-filter: blur(10px);
  transition: all 0.15s ease;
}

.hud-chip:hover,
.hud-chip.active {
  border-color: rgba(56, 189, 248, 0.65);
  color: #f0f9ff;
  background: rgba(14, 165, 233, 0.22);
}

/* Navigator Panel */
.cosmos-navigator {
  position: absolute;
  top: 14px;
  left: 16px;
  width: 300px;
  max-height: calc(100vh - 280px);
  display: flex;
  flex-direction: column;
  border-radius: 12px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(5, 8, 18, 0.78);
  backdrop-filter: blur(14px);
  z-index: 14;
  overflow: hidden;
}

.cosmos-navigator.collapsed {
  max-height: none;
  width: 220px;
}

.nav-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
}

.eyebrow {
  font-family: var(--font-mono);
  font-size: 0.62rem;
  letter-spacing: 0.14em;
  color: #38bdf8;
}

.nav-sub {
  font-family: var(--font-mono);
  font-size: 0.62rem;
  color: #94a3b8;
  margin-top: 2px;
}

.nav-sub.err {
  color: #f87171;
}

.collapse-btn {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.2);
  background: rgba(15, 23, 42, 0.7);
  color: #cbd5e1;
  cursor: pointer;
}

.search-wrap {
  position: relative;
  padding: 8px 10px 6px;
}

.cosmos-search {
  width: 100%;
  padding: 7px 26px 7px 10px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(10, 15, 30, 0.85);
  color: #f8fafc;
  font-size: 0.78rem;
  outline: none;
}

.cosmos-search:focus {
  border-color: #38bdf8;
}

.clear-x {
  position: absolute;
  right: 16px;
  top: 50%;
  transform: translateY(-45%);
  background: none;
  border: none;
  color: #94a3b8;
  cursor: pointer;
  font-size: 0.95rem;
}

.tab-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  padding: 4px 10px 8px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.1);
}

.tab-pill {
  padding: 3px 7px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: rgba(30, 41, 59, 0.55);
  color: #94a3b8;
  font-family: var(--font-mono);
  font-size: 0.6rem;
  letter-spacing: 0.04em;
  cursor: pointer;
}

.tab-pill:hover {
  color: #e2e8f0;
}

.tab-pill.active {
  background: rgba(14, 165, 233, 0.22);
  border-color: rgba(56, 189, 248, 0.45);
  color: #7dd3fc;
}

.dest-list {
  flex: 1;
  overflow-y: auto;
  padding: 4px 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.dest-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: #e2e8f0;
  text-align: left;
  cursor: pointer;
  transition: background 0.12s ease;
}

.dest-row:hover {
  background: rgba(30, 41, 59, 0.55);
}

.dest-row.active {
  background: rgba(14, 165, 233, 0.18);
  border-color: rgba(56, 189, 248, 0.35);
}

.dest-thumb {
  width: 24px;
  height: 24px;
  object-fit: contain;
  flex-shrink: 0;
}

.dest-thumb-placeholder {
  width: 18px;
  height: 18px;
  margin: 3px;
  border-radius: 50%;
  background: radial-gradient(circle at 35% 35%, #94a3b8, #1e293b);
  flex-shrink: 0;
}

.dest-kind-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.kind-landing { background: #34d399; }
.kind-collision { background: #f97316; }
.kind-insertion { background: #a78bfa; }
.kind-flyby { background: #22d3ee; }
.kind-launch { background: #38bdf8; }

.dest-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.dest-name {
  font-size: 0.78rem;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.dest-meta {
  font-family: var(--font-mono);
  font-size: 0.6rem;
  color: #94a3b8;
}

/* Bottom-left Telemetry Dossier */
.body-dossier {
  position: absolute;
  left: 16px;
  bottom: 16px;
  width: min(460px, calc(100vw - 92px));
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(5, 8, 18, 0.8);
  backdrop-filter: blur(14px);
  z-index: 14;
}

.dossier-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.dossier-title {
  font-size: 1.35rem;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: #f8fafc;
  margin-top: 2px;
}

.dossier-ext {
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  color: #cbd5e1;
  text-decoration: none;
  font-family: var(--font-mono);
  font-size: 0.64rem;
  white-space: nowrap;
}

.dossier-ext:hover {
  border-color: #38bdf8;
  color: #7dd3fc;
}

.dossier-meta {
  font-family: var(--font-mono);
  font-size: 0.65rem;
  letter-spacing: 0.06em;
  color: #94a3b8;
  margin-top: 4px;
}

.dossier-section {
  margin-top: 10px;
}

.section-label {
  font-family: var(--font-mono);
  font-size: 0.58rem;
  letter-spacing: 0.12em;
  color: #64748b;
  margin-bottom: 5px;
}

.event-chip-row,
.book-chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.event-launch-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px;
  border-radius: 6px;
  border: 1px solid rgba(52, 211, 153, 0.32);
  background: rgba(16, 185, 129, 0.12);
  color: #a7f3d0;
  font-size: 0.68rem;
  cursor: pointer;
  transition: all 0.15s ease;
}

.event-launch-chip:hover {
  background: rgba(16, 185, 129, 0.25);
  border-color: #34d399;
}

.play-tri {
  font-size: 0.55rem;
}

.book-mini-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border-radius: 6px;
  border: 1px solid rgba(167, 139, 250, 0.28);
  background: rgba(139, 92, 246, 0.12);
  color: #ddd6fe;
  font-size: 0.68rem;
  text-decoration: none;
}

.book-mini-chip:hover {
  border-color: #a78bfa;
}

.ev-year {
  font-family: var(--font-mono);
  font-size: 0.6rem;
  opacity: 0.72;
}

.dossier-actions {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}

.action-btn {
  padding: 6px 11px;
  border-radius: 7px;
  border: 1px solid rgba(56, 189, 248, 0.42);
  background: rgba(14, 165, 233, 0.18);
  color: #e0f2fe;
  font-family: var(--font-mono);
  font-size: 0.66rem;
  cursor: pointer;
}

.action-btn:hover {
  background: rgba(14, 165, 233, 0.3);
}

.action-btn.ghost {
  border-color: rgba(148, 163, 184, 0.25);
  background: rgba(15, 23, 42, 0.65);
  color: #94a3b8;
}

/* Full-screen Event Theater Playback Bar */
.event-theater-bar {
  position: absolute;
  left: 50%;
  bottom: 18px;
  transform: translateX(-50%);
  width: min(740px, calc(100vw - 88px));
  padding: 14px 18px;
  border-radius: 14px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(4, 8, 18, 0.86);
  backdrop-filter: blur(16px);
  z-index: 18;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.theater-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.theater-badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.theater-phase {
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid rgba(56, 189, 248, 0.4);
  font-family: var(--font-mono);
  font-size: 0.62rem;
  letter-spacing: 0.08em;
}

.theater-date,
.theater-world {
  font-family: var(--font-mono);
  font-size: 0.65rem;
  color: #94a3b8;
}

.theater-title {
  font-size: 1.05rem;
  font-weight: 600;
  color: #f8fafc;
}

.theater-summary {
  font-size: 0.76rem;
  color: #cbd5e1;
  margin-top: 2px;
}

.exit-theater-btn {
  padding: 5px 10px;
  border-radius: 7px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  background: rgba(15, 23, 42, 0.8);
  color: #e2e8f0;
  font-family: var(--font-mono);
  font-size: 0.66rem;
  cursor: pointer;
  white-space: nowrap;
}

.exit-theater-btn:hover {
  border-color: #38bdf8;
  color: #7dd3fc;
}

.theater-telemetry {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  font-family: var(--font-mono);
  font-size: 0.64rem;
  letter-spacing: 0.06em;
  color: #94a3b8;
}

.theater-sim-tag {
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  color: #64748b;
  font-size: 0.56rem;
  letter-spacing: 0.1em;
}

.theater-controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.t-btn {
  min-width: 28px;
  height: 28px;
  padding: 0 7px;
  border-radius: 7px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: rgba(15, 23, 42, 0.85);
  color: #f1f5f9;
  font-family: var(--font-mono);
  font-size: 0.72rem;
  cursor: pointer;
}

.t-btn:hover {
  border-color: #38bdf8;
  color: #38bdf8;
}

.theater-scrubber {
  flex: 1;
  height: 7px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.22);
  cursor: pointer;
  overflow: hidden;
}

.theater-scrubber-fill {
  height: 100%;
  border-radius: 999px;
}

@media (max-width: 768px) {
  .cosmos-navigator {
    width: calc(100vw - 84px);
    max-height: 44vh;
  }

  .body-dossier {
    width: calc(100vw - 84px);
    padding: 11px 12px;
  }
}
</style>
