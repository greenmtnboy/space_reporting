import type { AnimationProfile, HistoricEvent, LaunchOrbitRegime } from '../composables/useCosmicData'

export interface EventFrameState {
  phase: string
  altitudeLabel: string
  velocityLabel: string
  missionClock: string
  accent: string
}

const SUN_ALIGN_DELTA = -0.32

function hashStr(s: string): number {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

function seededRand(seed: number) {
  let a = seed >>> 0
  return () => {
    a |= 0
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v))
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t
}

function easeOutCubic(t: number): number {
  return 1 - Math.pow(1 - clamp01(t), 3)
}

function easeInOutQuad(t: number): number {
  const x = clamp01(t)
  return x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2
}

export function getEventFrameState(
  profile: AnimationProfile,
  progress: number,
  orbitRegime: LaunchOrbitRegime | null = null
): EventFrameState {
  const t = clamp01(progress)
  switch (profile) {
    case 'orbital-launch': {
      const regime = orbitRegime || 'leo'
      const cfg =
        regime === 'deep-space'
          ? { maxAlt: 18500, maxVel: 11.4, finalPhase: 'EARTH ESCAPE · HELIOCENTRIC', totalSec: 900, accent: '#a78bfa' }
          : regime === 'lunar'
            ? { maxAlt: 12400, maxVel: 10.9, finalPhase: 'TLI · TRANSLUNAR INJECTION', totalSec: 840, accent: '#7dd3fc' }
            : regime === 'geo'
              ? { maxAlt: 35786, maxVel: 10.2, finalPhase: 'GTO / GEO TRANSFER BURN', totalSec: 1620, accent: '#60a5fa' }
              : regime === 'meo'
                ? { maxAlt: 20200, maxVel: 8.9, finalPhase: 'MEO TRANSFER INSERTION', totalSec: 1200, accent: '#38bdf8' }
                : { maxAlt: 420, maxVel: 7.7, finalPhase: 'SECO · LEO INSERTION', totalSec: 540, accent: '#38bdf8' }
      const secs = Math.round(t * cfg.totalSec)
      const mm = String(Math.floor(secs / 60)).padStart(2, '0')
      const ss = String(secs % 60).padStart(2, '0')
      const alt = Math.round(Math.pow(t, regime === 'leo' ? 1.35 : 2.1) * cfg.maxAlt)
      const vel = (0.1 + Math.pow(t, 1.15) * cfg.maxVel).toFixed(2)
      const phase =
        t < 0.16
          ? 'LIFTOFF · IGNITION'
          : t < 0.45
            ? 'MAX-Q · GRAVITY TURN'
            : t < 0.56
              ? 'MECO · STAGE SEP'
              : t < 0.84
                ? regime === 'deep-space' || regime === 'lunar'
                  ? 'ESCAPE / TLI BURN'
                  : 'SECOND STAGE BURN'
                : cfg.finalPhase
      return {
        phase,
        altitudeLabel: `ALT ${alt.toLocaleString()} KM`,
        velocityLabel: `VEL ${vel} KM/S`,
        missionClock: `T+${mm}:${ss}`,
        accent: cfg.accent,
      }
    }
    case 'atmo-entry': {
      const alt = Math.max(0, Math.round((1 - easeOutCubic(Math.min(1, t / 0.82))) * 125))
      const vel = Math.max(0, (1 - easeOutCubic(Math.min(1, t / 0.82))) * 5.8).toFixed(2)
      const phase =
        t < 0.14
          ? 'ENTRY INTERFACE'
          : t < 0.46
            ? 'PEAK HEATING · PLASMA'
            : t < 0.72
              ? 'CHUTE DEPLOY · DECEL'
              : t < 0.84
                ? 'POWERED DESCENT'
                : 'TOUCHDOWN CONFIRMED'
      return {
        phase,
        altitudeLabel: `ALT ${alt} KM`,
        velocityLabel: `VEL ${vel} KM/S`,
        missionClock: `E+${String(Math.round(t * 420)).padStart(3, '0')}S`,
        accent: '#f59e0b',
      }
    }
    case 'comet-bounce': {
      const alt =
        t < 0.4
          ? Math.round((1 - t / 0.4) * 18)
          : t < 0.62
            ? Math.round(Math.sin(((t - 0.4) / 0.22) * Math.PI) * 1.1 * 10) / 10
            : t < 0.78
              ? Math.round(Math.sin(((t - 0.62) / 0.16) * Math.PI) * 0.35 * 10) / 10
              : 0
      const phase =
        t < 0.38
          ? 'BALLISTIC DESCENT'
          : t < 0.46
            ? 'FIRST CONTACT · AGILKIA'
            : t < 0.76
              ? 'LOW-G BOUNCE ARC'
              : 'SETTLED · ABYDOS'
      return {
        phase,
        altitudeLabel: `ALT ${alt} KM`,
        velocityLabel: t < 0.76 ? 'VEL 0.001 KM/S' : 'VEL 0.000 KM/S',
        missionClock: `D+${String(Math.round(t * 140)).padStart(3, '0')}M`,
        accent: '#34d399',
      }
    }
    case 'kinetic-impact': {
      const dist = Math.max(0, Math.round((1 - Math.min(1, t / 0.56)) * 6200))
      const tMinus = Math.round((0.56 - t) * 180)
      const clock = tMinus >= 0 ? `T-${String(tMinus).padStart(3, '0')}S` : `T+${String(-tMinus).padStart(3, '0')}S`
      const phase =
        t < 0.35
          ? 'TERMINAL GUIDANCE'
          : t < 0.55
            ? 'FINAL CLOSING · LOCK'
            : t < 0.66
              ? 'KINETIC IMPACT'
              : 'EJECTA PLUME EXPANSION'
      return {
        phase,
        altitudeLabel: `RNG ${dist.toLocaleString()} KM`,
        velocityLabel: t < 0.56 ? 'REL 10.2 KM/S' : 'EJECTA 1.8 KM/S',
        missionClock: clock,
        accent: '#f97316',
      }
    }
    case 'atmo-plunge': {
      const alt = Math.max(0, Math.round((1 - Math.min(1, t / 0.78)) * 1800))
      const phase =
        t < 0.28
          ? 'FINAL ORBITAL DIVE'
          : t < 0.62
            ? 'UPPER ATMOSPHERE ENTRY'
            : t < 0.78
              ? 'THERMAL BREAKUP'
              : 'LOSS OF SIGNAL'
      return {
        phase,
        altitudeLabel: `ALT ${alt} KM`,
        velocityLabel: t < 0.78 ? 'VEL 34.9 KM/S' : 'SIGNAL LOST',
        missionClock: `F+${String(Math.round(t * 90)).padStart(2, '0')}M`,
        accent: '#fb7185',
      }
    }
    case 'flyby-pass': {
      const dist = Math.round(
        lerp(48000, 4950, 1 - Math.abs(t - 0.5) * 2)
      )
      const tMinus = Math.round((0.5 - t) * 240)
      const clock =
        tMinus >= 0 ? `CA-${String(tMinus).padStart(3, '0')}M` : `CA+${String(-tMinus).padStart(3, '0')}M`
      const phase =
        t < 0.34
          ? 'HYPERBOLIC APPROACH'
          : t < 0.64
            ? 'CLOSEST APPROACH · FLYBY'
            : 'OUTBOUND ESCAPE TRAJECTORY'
      return {
        phase,
        altitudeLabel: `RNG ${dist.toLocaleString()} KM`,
        velocityLabel: 'VEL 16.8 KM/S',
        missionClock: clock,
        accent: '#22d3ee',
      }
    }
    case 'orbit-capture': {
      const alt = Math.round(lerp(42000, 1850, easeInOutQuad(Math.min(1, t / 0.55))))
      const vel = lerp(5.4, 2.35, easeInOutQuad(Math.min(1, Math.max(0, (t - 0.32) / 0.3)))).toFixed(2)
      const phase =
        t < 0.34
          ? 'HYPERBOLIC APPROACH'
          : t < 0.58
            ? 'PERIAPSIS RETRO-BURN'
            : t < 0.76
              ? 'ORBIT CAPTURE CONFIRMED'
              : 'NOMINAL SCIENCE ORBIT'
      return {
        phase,
        altitudeLabel: `RNG ${alt.toLocaleString()} KM`,
        velocityLabel: `VEL ${vel} KM/S`,
        missionClock: `O+${String(Math.round(t * 96)).padStart(2, '0')}M`,
        accent: '#a78bfa',
      }
    }
    case 'vacuum-landing':
    default: {
      const alt = Math.max(0, Math.round((1 - easeOutCubic(Math.min(1, t / 0.78))) * 15))
      const vel = Math.max(0, (1 - easeOutCubic(Math.min(1, t / 0.78))) * 1.65).toFixed(2)
      const phase =
        t < 0.25
          ? 'POWERED DESCENT INITIATION'
          : t < 0.58
            ? 'BRAKING BURN · APPROACH'
            : t < 0.78
              ? 'TERMINAL HOVER · RETRO'
              : 'TOUCHDOWN · SURFACE OPS'
      return {
        phase,
        altitudeLabel: `ALT ${alt} KM`,
        velocityLabel: `VEL ${vel} KM/S`,
        missionClock: `P+${String(Math.round(t * 720)).padStart(3, '0')}S`,
        accent: '#34d399',
      }
    }
  }
}

// Shared image cache for event renderer
const plateImageCache = new Map<string, HTMLImageElement | null>()

export function getCachedPlate(url: string | null | undefined): HTMLImageElement | null {
  if (!url) return null
  if (plateImageCache.has(url)) {
    const img = plateImageCache.get(url)
    return img && img.complete && img.naturalWidth > 0 ? img : null
  }
  const img = new Image()
  img.crossOrigin = 'anonymous'
  img.src = url
  plateImageCache.set(url, img)
  return null
}

function drawWorldBody(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  radius: number,
  plate: HTMLImageElement | null,
  atmoColor: string | null,
  hasRings: boolean,
  seed: number,
  isIrregular: boolean
) {
  ctx.save()

  // Subtle atmospheric halo
  if (atmoColor) {
    const halo = ctx.createRadialGradient(cx, cy, radius * 0.88, cx, cy, radius * 1.24)
    halo.addColorStop(0, `${atmoColor}44`)
    halo.addColorStop(0.55, `${atmoColor}18`)
    halo.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = halo
    ctx.beginPath()
    ctx.arc(cx, cy, radius * 1.24, 0, Math.PI * 2)
    ctx.fill()
  }

  if (plate) {
    ctx.save()
    ctx.translate(cx, cy)
    ctx.rotate(SUN_ALIGN_DELTA)
    ctx.scale(-1, 1)
    const drawSize = hasRings ? radius * 3.1 : radius * 2.12
    ctx.drawImage(plate, -drawSize / 2, -drawSize / 2, drawSize, drawSize)
    ctx.restore()
  } else {
    // Procedural sunlit sphere or irregular comet/asteroid
    ctx.save()
    ctx.translate(cx, cy)
    ctx.beginPath()
    if (isIrregular) {
      const rand = seededRand(seed)
      const steps = 28
      for (let i = 0; i <= steps; i++) {
        const ang = (i / steps) * Math.PI * 2
        const wobble = 0.78 + 0.22 * Math.sin(ang * 2 + seed) + (rand() - 0.5) * 0.08
        const rx = Math.cos(ang) * radius * wobble * 1.15
        const ry = Math.sin(ang) * radius * wobble * 0.85
        if (i === 0) ctx.moveTo(rx, ry)
        else ctx.lineTo(rx, ry)
      }
      ctx.closePath()
    } else {
      ctx.arc(0, 0, radius, 0, Math.PI * 2)
    }

    const grad = ctx.createRadialGradient(
      radius * 0.38,
      -radius * 0.38,
      radius * 0.1,
      0,
      0,
      radius * 1.15
    )
    grad.addColorStop(0, atmoColor ? '#f8fafc' : '#cbd5e1')
    grad.addColorStop(0.35, atmoColor || '#64748b')
    grad.addColorStop(0.82, '#1e293b')
    grad.addColorStop(1, '#05070e')
    ctx.fillStyle = grad
    ctx.fill()

    // Crisp sunlit rim highlight
    ctx.strokeStyle = atmoColor ? `${atmoColor}88` : 'rgba(226,232,240,0.32)'
    ctx.lineWidth = 1.2
    ctx.stroke()
    ctx.restore()
  }

  ctx.restore()
}

function drawCraftMarker(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  angleRad: number,
  accent: string,
  craftPlate: HTMLImageElement | null,
  scale = 1
) {
  ctx.save()
  ctx.translate(x, y)

  // Soft beacon glow
  const glow = ctx.createRadialGradient(0, 0, 1, 0, 0, 18 * scale)
  glow.addColorStop(0, `${accent}cc`)
  glow.addColorStop(0.45, `${accent}33`)
  glow.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = glow
  ctx.beginPath()
  ctx.arc(0, 0, 18 * scale, 0, Math.PI * 2)
  ctx.fill()

  if (craftPlate && scale >= 0.95) {
    ctx.drawImage(craftPlate, -14 * scale, -14 * scale, 28 * scale, 28 * scale)
  } else {
    ctx.rotate(angleRad)
    ctx.fillStyle = '#f8fafc'
    ctx.beginPath()
    ctx.moveTo(7 * scale, 0)
    ctx.lineTo(-5 * scale, -4.2 * scale)
    ctx.lineTo(-3 * scale, 0)
    ctx.lineTo(-5 * scale, 4.2 * scale)
    ctx.closePath()
    ctx.fill()
  }

  ctx.restore()
}

function drawPlume(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  dirX: number,
  dirY: number,
  length: number,
  width: number,
  innerColor: string,
  outerColor: string
) {
  ctx.save()
  const tipX = x + dirX * length
  const tipY = y + dirY * length
  const perpX = -dirY * width
  const perpY = dirX * width

  const grad = ctx.createLinearGradient(x, y, tipX, tipY)
  grad.addColorStop(0, innerColor)
  grad.addColorStop(0.5, outerColor)
  grad.addColorStop(1, 'rgba(0,0,0,0)')

  ctx.fillStyle = grad
  ctx.beginPath()
  ctx.moveTo(x + perpX * 0.45, y + perpY * 0.45)
  ctx.lineTo(tipX, tipY)
  ctx.lineTo(x - perpX * 0.45, y - perpY * 0.45)
  ctx.closePath()
  ctx.fill()
  ctx.restore()
}

export interface RenderEventOptions {
  transparentBg?: boolean
  compact?: boolean
}

export function renderEventFrame(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  event: HistoricEvent,
  progress: number,
  options: RenderEventOptions = {}
): EventFrameState {
  const t = clamp01(progress)
  const seed = hashStr(event.id)
  const state = getEventFrameState(event.animationProfile, t, event.orbitRegime || null)
  const plate = getCachedPlate(event.bodyPlateUrl)
  const craftPlate = getCachedPlate(event.craftPlateUrl)
  const rocketPlate = getCachedPlate(event.rocketPlateUrl)
  const isIrregular = event.bodyCategory === 'Comet' || event.bodyCategory === 'Asteroid'

  ctx.save()
  if (!options.transparentBg) {
    // Deep Interstellar/Expanse backdrop
    const bg = ctx.createLinearGradient(0, 0, w, h)
    bg.addColorStop(0, '#02040a')
    bg.addColorStop(0.6, '#050814')
    bg.addColorStop(1, '#080c19')
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, w, h)

    // Subtle upper-right sunlight wash
    const sunWash = ctx.createRadialGradient(w * 0.92, h * 0.08, 4, w * 0.92, h * 0.08, Math.max(w, h) * 0.55)
    sunWash.addColorStop(0, 'rgba(255, 244, 214, 0.14)')
    sunWash.addColorStop(0.4, 'rgba(147, 197, 253, 0.04)')
    sunWash.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = sunWash
    ctx.fillRect(0, 0, w, h)

    // Deterministic starfield
    const rand = seededRand(seed ^ 0x9e3779b9)
    const starCount = options.compact ? 48 : 95
    for (let i = 0; i < starCount; i++) {
      const sx = rand() * w
      const sy = rand() * h
      const sr = 0.45 + rand() * 1.05
      const sa = 0.18 + rand() * 0.65
      ctx.fillStyle = `rgba(226, 236, 255, ${sa.toFixed(2)})`
      ctx.beginPath()
      ctx.arc(sx, sy, sr, 0, Math.PI * 2)
      ctx.fill()
    }
  }

  const profile = event.animationProfile
  const scale = Math.min(w, h) / 360

  if (profile === 'orbital-launch') {
    // Curved Earth horizon at bottom-left, gravity turn rising to upper-right orbit
    const earthR = Math.max(w, h) * 0.85
    const earthCx = w * 0.22
    const earthCy = h * 0.96 + earthR * 0.82

    // Atmospheric rim glow
    const rim = ctx.createRadialGradient(earthCx, earthCy, earthR * 0.97, earthCx, earthCy, earthR * 1.07)
    rim.addColorStop(0, 'rgba(56, 189, 248, 0.45)')
    rim.addColorStop(0.45, 'rgba(56, 189, 248, 0.16)')
    rim.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = rim
    ctx.beginPath()
    ctx.arc(earthCx, earthCy, earthR * 1.07, 0, Math.PI * 2)
    ctx.fill()

    // Earth curvature surface
    const surf = ctx.createRadialGradient(
      earthCx + earthR * 0.18,
      earthCy - earthR * 0.96,
      earthR * 0.05,
      earthCx,
      earthCy,
      earthR
    )
    surf.addColorStop(0, '#1e3a5f')
    surf.addColorStop(0.5, '#0b192c')
    surf.addColorStop(1, '#020612')
    ctx.fillStyle = surf
    ctx.beginPath()
    ctx.arc(earthCx, earthCy, earthR, 0, Math.PI * 2)
    ctx.fill()
    ctx.strokeStyle = 'rgba(125, 211, 252, 0.5)'
    ctx.lineWidth = 1.5
    ctx.stroke()

    // Orbit-regime-aware ascent Bezier curve (LEO hugs horizon; GTO/MEO climbs high;
    // Lunar TLI aims toward miniature Moon; Deep Space breaks steeply into escape).
    const regime = event.orbitRegime || 'leo'
    const p0x = w * 0.18
    const p0y = earthCy - Math.sqrt(Math.max(0, earthR * earthR - (p0x - earthCx) ** 2))
    let p1x = w * 0.22
    let p1y = h * 0.36
    let p2x = w * 0.56
    let p2y = h * 0.3
    let p3x = w * 0.9
    let p3y = h * 0.48
    if (regime === 'meo') {
      p1x = w * 0.22
      p1y = h * 0.26
      p2x = w * 0.55
      p2y = h * 0.2
      p3x = w * 0.9
      p3y = h * 0.32
    } else if (regime === 'geo') {
      p1x = w * 0.2
      p1y = h * 0.2
      p2x = w * 0.52
      p2y = h * 0.12
      p3x = w * 0.91
      p3y = h * 0.22
    } else if (regime === 'lunar') {
      p1x = w * 0.2
      p1y = h * 0.24
      p2x = w * 0.5
      p2y = h * 0.16
      p3x = w * 0.84
      p3y = h * 0.2
    } else if (regime === 'deep-space') {
      p1x = w * 0.2
      p1y = h * 0.22
      p2x = w * 0.48
      p2y = h * 0.14
      p3x = w * 0.94
      p3y = h * 0.1
    }

    const evalBezier = (u: number): [number, number] => {
      const m = 1 - u
      const x = m * m * m * p0x + 3 * m * m * u * p1x + 3 * m * u * u * p2x + u * u * u * p3x
      const y = m * m * m * p0y + 3 * m * m * u * p1y + 3 * m * u * u * p2y + u * u * u * p3y
      return [x, y]
    }

    // Subtle target orbit visual cue for Lunar TLI or GEO transfer
    if (regime === 'lunar') {
      ctx.save()
      const moonGrad = ctx.createRadialGradient(p3x + 3, p3y - 3, 1, p3x, p3y, 12 * scale)
      moonGrad.addColorStop(0, '#f1f5f9')
      moonGrad.addColorStop(0.55, '#94a3b8')
      moonGrad.addColorStop(1, '#1e293b')
      ctx.fillStyle = moonGrad
      ctx.beginPath()
      ctx.arc(p3x, p3y, 10 * scale, 0, Math.PI * 2)
      ctx.fill()
      ctx.font = '9px "SF Mono", Consolas, monospace'
      ctx.fillStyle = 'rgba(203, 213, 225, 0.72)'
      ctx.fillText('LUNA', p3x - 12, p3y + 18 * scale)
      ctx.restore()
    } else if (regime === 'geo') {
      ctx.save()
      ctx.strokeStyle = 'rgba(96, 165, 250, 0.22)'
      ctx.setLineDash([2, 4])
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.arc(earthCx, earthCy, earthR + h * 0.56, -Math.PI * 0.72, -Math.PI * 0.24)
      ctx.stroke()
      ctx.setLineDash([])
      ctx.restore()
    }

    // Guide trajectory hairline
    ctx.strokeStyle = `${state.accent}44`
    ctx.setLineDash([4, 5])
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(p0x, p0y)
    ctx.bezierCurveTo(p1x, p1y, p2x, p2y, p3x, p3y)
    ctx.stroke()
    ctx.setLineDash([])

    // Glowing traversed ascent arc
    const samples = 44
    ctx.strokeStyle = state.accent
    ctx.lineWidth = 2.2
    ctx.beginPath()
    for (let i = 0; i <= samples; i++) {
      const u = (i / samples) * t
      const [x, y] = evalBezier(u)
      if (i === 0) ctx.moveTo(x, y)
      else ctx.lineTo(x, y)
    }
    ctx.stroke()

    // Launch pad pulse + spaceport label
    ctx.fillStyle = 'rgba(251, 191, 36, 0.9)'
    ctx.beginPath()
    ctx.arc(p0x, p0y, 3.2, 0, Math.PI * 2)
    ctx.fill()
    if (event.site) {
      const shortSite = event.site.split(',')[0].slice(0, 26).toUpperCase()
      ctx.font = '9px "SF Mono", Consolas, monospace'
      ctx.fillStyle = 'rgba(226, 232, 240, 0.76)'
      ctx.fillText(shortSite, p0x + 8, p0y + 12)
    }

    // Current spacecraft position & tangent
    const [cx, cy] = evalBezier(t)
    const [nx, ny] = evalBezier(Math.min(1, t + 0.015))
    const dx = nx - cx
    const dy = ny - cy
    const len = Math.hypot(dx, dy) || 1
    const ux = dx / len
    const uy = dy / len

    // Active engine plume (stage 1 before 0.48, stage 2 from 0.53..0.86)
    if (t > 0.01 && (t < 0.48 || (t > 0.53 && t < 0.86))) {
      const pLen = (t < 0.48 ? 36 : 22) * scale * (0.85 + 0.15 * Math.sin(t * 95))
      drawPlume(
        ctx,
        cx,
        cy,
        -ux,
        -uy,
        pLen,
        (t < 0.48 ? 8 : 5) * scale,
        'rgba(255,250,220,0.95)',
        t < 0.48 ? 'rgba(249,115,22,0.75)' : 'rgba(56,189,248,0.75)'
      )
    }

    // Jettisoned first stage drifting back after MECO
    if (t >= 0.48) {
      const sepT = (t - 0.48) / 0.52
      const [sx0, sy0] = evalBezier(0.48)
      const bx = sx0 + sepT * w * 0.09
      const by = sy0 + sepT * sepT * h * 0.34
      ctx.save()
      ctx.translate(bx, by)
      ctx.rotate(sepT * 3.2)
      ctx.strokeStyle = `rgba(148, 163, 184, ${(1 - sepT * 0.8).toFixed(2)})`
      ctx.lineWidth = 2.5
      ctx.beginPath()
      ctx.moveTo(-6, 0)
      ctx.lineTo(6, 0)
      ctx.stroke()
      ctx.restore()
    }

    const headingRad = Math.atan2(uy, ux)
    if (rocketPlate && t < 0.82) {
      // Rocket plates are rendered vertically (nose up), so +PI/2 aligns nose forward along tangent
      ctx.save()
      ctx.translate(cx, cy)
      ctx.rotate(headingRad + Math.PI / 2)
      const rSize = (t < 0.48 ? 38 : 26) * Math.max(0.75, scale * 0.9)
      ctx.drawImage(rocketPlate, -rSize / 2, -rSize / 2, rSize, rSize)
      ctx.restore()
    } else {
      drawCraftMarker(ctx, cx, cy, headingRad, '#38bdf8', craftPlate, Math.max(0.8, scale * 0.9))
    }
  } else if (profile === 'flyby-pass') {
    // Hyperbolic gravity-assist flyby swing past target world (no orbit capture)
    const cx = w * 0.54
    const cy = h * 0.54
    const worldR = Math.min(w, h) * (event.hasRings ? 0.17 : 0.21)
    drawWorldBody(ctx, cx, cy, worldR, plate, event.atmosphereColor, event.hasRings, seed, isIrregular)

    const p0x = w * 0.06
    const p0y = h * 0.78
    const ctrlX = cx - worldR * 0.35
    const ctrlY = cy - worldR * 1.95
    const p2x = w * 0.94
    const p2y = h * 0.26

    const evalQuad = (u: number): [number, number] => {
      const m = 1 - u
      return [
        m * m * p0x + 2 * m * u * ctrlX + u * u * p2x,
        m * m * p0y + 2 * m * u * ctrlY + u * u * p2y,
      ]
    }

    // Full hyperbolic path hairline
    ctx.strokeStyle = 'rgba(34, 211, 238, 0.25)'
    ctx.setLineDash([4, 5])
    ctx.lineWidth = 1.2
    ctx.beginPath()
    ctx.moveTo(p0x, p0y)
    ctx.quadraticCurveTo(ctrlX, ctrlY, p2x, p2y)
    ctx.stroke()
    ctx.setLineDash([])

    // Traversed flyby arc
    ctx.strokeStyle = '#22d3ee'
    ctx.lineWidth = 2
    ctx.beginPath()
    for (let i = 0; i <= 40; i++) {
      const [x, y] = evalQuad((i / 40) * t)
      if (i === 0) ctx.moveTo(x, y)
      else ctx.lineTo(x, y)
    }
    ctx.stroke()

    // Closest approach marker + instrument scan cone during flyby window
    const [caX, caY] = evalQuad(0.5)
    ctx.strokeStyle = 'rgba(34, 211, 238, 0.35)'
    ctx.setLineDash([2, 3])
    ctx.beginPath()
    ctx.moveTo(caX, caY)
    ctx.lineTo(cx, cy)
    ctx.stroke()
    ctx.setLineDash([])

    const [sx, sy] = evalQuad(t)
    const [nx, ny] = evalQuad(Math.min(1, t + 0.015))
    const ang = Math.atan2(ny - sy, nx - sx)

    if (t >= 0.32 && t <= 0.68) {
      // Science imaging scan cone pointed at target body
      const toBodyAng = Math.atan2(cy - sy, cx - sx)
      const scanDist = Math.hypot(cx - sx, cy - sy) * 0.82
      ctx.save()
      ctx.fillStyle = 'rgba(34, 211, 238, 0.14)'
      ctx.beginPath()
      ctx.moveTo(sx, sy)
      ctx.arc(sx, sy, scanDist, toBodyAng - 0.18, toBodyAng + 0.18)
      ctx.closePath()
      ctx.fill()
      ctx.restore()
    }

    drawCraftMarker(ctx, sx, sy, ang, '#22d3ee', craftPlate, Math.max(0.8, scale * 0.9))
  } else if (profile === 'orbit-capture') {
    const cx = w * 0.52
    const cy = h * 0.52
    const worldR = Math.min(w, h) * (event.hasRings ? 0.17 : 0.21)
    drawWorldBody(ctx, cx, cy, worldR, plate, event.atmosphereColor, event.hasRings, seed, isIrregular)

    // Elliptical target capture orbit
    const rx = worldR * 2.15
    const ry = worldR * 1.18
    const tilt = -0.22

    ctx.save()
    ctx.translate(cx, cy)
    ctx.rotate(tilt)

    // Target capture orbit hairline
    ctx.strokeStyle = t >= 0.52 ? 'rgba(167, 139, 250, 0.55)' : 'rgba(167, 139, 250, 0.22)'
    ctx.setLineDash(t >= 0.52 ? [] : [4, 5])
    ctx.lineWidth = t >= 0.52 ? 1.6 : 1
    ctx.beginPath()
    ctx.ellipse(-rx * 0.22, 0, rx, ry, 0, 0, Math.PI * 2)
    ctx.stroke()
    ctx.setLineDash([])

    // Incoming hyperbolic approach curve joining periapsis at (rx*0.78, 0)
    const periX = rx * 0.78
    const periY = 0
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.28)'
    ctx.lineWidth = 1.2
    ctx.beginPath()
    ctx.moveTo(-w * 0.52, -h * 0.34)
    ctx.quadraticCurveTo(periX * 1.15, -ry * 1.45, periX, periY)
    ctx.stroke()

    let sx: number
    let sy: number
    let ang: number
    if (t < 0.42) {
      const u = t / 0.42
      const m = 1 - u
      const p0x = -w * 0.52
      const p0y = -h * 0.34
      const cpx = periX * 1.15
      const cpy = -ry * 1.45
      sx = m * m * p0x + 2 * m * u * cpx + u * u * periX
      sy = m * m * p0y + 2 * m * u * cpy + u * u * periY
      const tx = 2 * m * (cpx - p0x) + 2 * u * (periX - cpx)
      const ty = 2 * m * (cpy - p0y) + 2 * u * (periY - cpy)
      ang = Math.atan2(ty, tx)
    } else {
      const u = (t - 0.42) / 0.58
      const theta = u * Math.PI * 2.1
      sx = -rx * 0.22 + Math.cos(theta) * rx
      sy = Math.sin(theta) * ry
      ang = Math.atan2(Math.cos(theta) * ry, -Math.sin(theta) * rx)
    }

    // Retro-burn plume near periapsis (t = 0.36..0.58)
    if (t >= 0.34 && t <= 0.58) {
      drawPlume(
        ctx,
        sx,
        sy,
        Math.cos(ang),
        Math.sin(ang),
        28 * scale,
        6.5 * scale,
        'rgba(255,248,220,0.95)',
        'rgba(245,158,11,0.8)'
      )
    }

    drawCraftMarker(ctx, sx, sy, ang, '#a78bfa', craftPlate, Math.max(0.8, scale * 0.9))
    ctx.restore()
  } else if (profile === 'kinetic-impact') {
    const cx = w * 0.62
    const cy = h * 0.52
    const worldR = Math.min(w, h) * 0.23
    drawWorldBody(ctx, cx, cy, worldR, plate, event.atmosphereColor, event.hasRings, seed, isIrregular)

    const impactX = cx - worldR * 0.72
    const impactY = cy - worldR * 0.14
    const startX = w * 0.08
    const startY = h * 0.28

    // Approach vector hairline
    ctx.strokeStyle = 'rgba(249, 115, 22, 0.32)'
    ctx.setLineDash([4, 4])
    ctx.lineWidth = 1.2
    ctx.beginPath()
    ctx.moveTo(startX, startY)
    ctx.lineTo(impactX, impactY)
    ctx.stroke()
    ctx.setLineDash([])

    // Tactical targeting reticle on impact point before impact
    if (t < 0.58) {
      const retR = lerp(24, 9, clamp01(t / 0.56)) * scale
      ctx.strokeStyle = 'rgba(249, 115, 22, 0.75)'
      ctx.lineWidth = 1.1
      ctx.beginPath()
      ctx.arc(impactX, impactY, retR, 0, Math.PI * 2)
      ctx.stroke()
      ctx.beginPath()
      ctx.moveTo(impactX - retR - 5, impactY)
      ctx.lineTo(impactX - retR + 3, impactY)
      ctx.moveTo(impactX + retR - 3, impactY)
      ctx.lineTo(impactX + retR + 5, impactY)
      ctx.stroke()
    }

    if (t < 0.56) {
      const u = t / 0.56
      const px = lerp(startX, impactX, u)
      const py = lerp(startY, impactY, u)
      const ang = Math.atan2(impactY - startY, impactX - startX)
      // High-velocity motion trail
      drawPlume(
        ctx,
        px,
        py,
        -Math.cos(ang),
        -Math.sin(ang),
        34 * scale,
        3.5 * scale,
        'rgba(255,237,213,0.9)',
        'rgba(249,115,22,0.5)'
      )
      drawCraftMarker(ctx, px, py, ang, '#f97316', craftPlate, Math.max(0.8, scale * 0.85))
    } else {
      // Impact flash + expanding shockwave + directional ejecta particles!
      const impT = (t - 0.56) / 0.44
      const flashAlpha = Math.max(0, 1 - impT * 3.2)
      if (flashAlpha > 0) {
        const flashR = (16 + impT * 90) * scale
        const flash = ctx.createRadialGradient(impactX, impactY, 1, impactX, impactY, flashR)
        flash.addColorStop(0, `rgba(255, 255, 245, ${flashAlpha.toFixed(2)})`)
        flash.addColorStop(0.4, `rgba(251, 146, 60, ${(flashAlpha * 0.75).toFixed(2)})`)
        flash.addColorStop(1, 'rgba(0,0,0,0)')
        ctx.fillStyle = flash
        ctx.beginPath()
        ctx.arc(impactX, impactY, flashR, 0, Math.PI * 2)
        ctx.fill()
      }

      // Expanding shock rings
      for (const offset of [0, 0.14]) {
        const rT = clamp01((impT - offset) / (1 - offset))
        if (rT <= 0) continue
        ctx.strokeStyle = `rgba(251, 146, 60, ${((1 - rT) * 0.75).toFixed(2)})`
        ctx.lineWidth = Math.max(0.8, 2.2 * (1 - rT))
        ctx.beginPath()
        ctx.arc(impactX, impactY, (8 + easeOutCubic(rT) * 86) * scale, 0, Math.PI * 2)
        ctx.stroke()
      }

      // Ejecta cone particles spraying back into space
      const pRand = seededRand(seed ^ 0x55aa55aa)
      const baseAngle = Math.atan2(startY - impactY, startX - impactX)
      for (let i = 0; i < 28; i++) {
        const spread = (pRand() - 0.5) * 1.15
        const speed = (28 + pRand() * 96) * scale
        const dist = easeOutCubic(impT) * speed
        const ex = impactX + Math.cos(baseAngle + spread) * dist
        const ey = impactY + Math.sin(baseAngle + spread) * dist
        const alpha = (1 - impT * 0.82) * (0.45 + pRand() * 0.55)
        ctx.fillStyle =
          i % 3 === 0
            ? `rgba(255, 237, 213, ${alpha.toFixed(2)})`
            : `rgba(251, 146, 60, ${alpha.toFixed(2)})`
        ctx.beginPath()
        ctx.arc(ex, ey, (0.9 + pRand() * 1.8) * scale, 0, Math.PI * 2)
        ctx.fill()
      }
    }
  } else if (profile === 'atmo-plunge') {
    const cx = w * 0.58
    const cy = h * 0.54
    const worldR = Math.min(w, h) * (event.hasRings ? 0.2 : 0.27)
    drawWorldBody(ctx, cx, cy, worldR, plate, event.atmosphereColor, event.hasRings, seed, false)

    const p0x = w * 0.1
    const p0y = h * 0.22
    const p1x = cx - worldR * 0.3
    const p1y = cy - worldR * 1.2
    const p2x = cx - worldR * 0.45
    const p2y = cy - worldR * 0.3

    ctx.strokeStyle = 'rgba(251, 113, 133, 0.28)'
    ctx.setLineDash([4, 5])
    ctx.lineWidth = 1.1
    ctx.beginPath()
    ctx.moveTo(p0x, p0y)
    ctx.quadraticCurveTo(p1x, p1y, p2x, p2y)
    ctx.stroke()
    ctx.setLineDash([])

    if (t < 0.78) {
      const u = t / 0.78
      const m = 1 - u
      const sx = m * m * p0x + 2 * m * u * p1x + u * u * p2x
      const sy = m * m * p0y + 2 * m * u * p1y + u * u * p2y
      const tx = 2 * m * (p1x - p0x) + 2 * u * (p2x - p1x)
      const ty = 2 * m * (p1y - p0y) + 2 * u * (p2y - p1y)
      const len = Math.hypot(tx, ty) || 1
      if (u > 0.35) {
        const heat = (u - 0.35) / 0.65
        drawPlume(
          ctx,
          sx,
          sy,
          -tx / len,
          -ty / len,
          (18 + heat * 40) * scale,
          (4 + heat * 6) * scale,
          'rgba(255,241,242,0.95)',
          'rgba(251,113,133,0.85)'
        )
      }
      drawCraftMarker(ctx, sx, sy, Math.atan2(ty, tx), '#fb7185', craftPlate, Math.max(0.8, scale * 0.85))
    } else {
      // Loss-of-signal expanding pulse at plunge point
      const losT = (t - 0.78) / 0.22
      ctx.strokeStyle = `rgba(251, 113, 133, ${(1 - losT).toFixed(2)})`
      ctx.lineWidth = 1.6
      ctx.beginPath()
      ctx.arc(p2x, p2y, (6 + losT * 34) * scale, 0, Math.PI * 2)
      ctx.stroke()
    }
  } else {
    // Landings: vacuum-landing, atmo-entry, comet-bounce
    const cx = w * 0.56
    const cy = h * 0.58
    const worldR = Math.min(w, h) * 0.25
    drawWorldBody(ctx, cx, cy, worldR, plate, event.atmosphereColor, event.hasRings, seed, isIrregular)

    const landX = cx - worldR * 0.55
    const landY = cy - worldR * 0.64
    const startX = w * 0.1
    const startY = h * 0.18
    const ctrlX = cx - worldR * 1.45
    const ctrlY = cy - worldR * 1.15

    // Descent guide arc
    ctx.strokeStyle = `${state.accent}44`
    ctx.setLineDash([4, 4])
    ctx.lineWidth = 1.1
    ctx.beginPath()
    ctx.moveTo(startX, startY)
    ctx.quadraticCurveTo(ctrlX, ctrlY, landX, landY)
    ctx.stroke()
    ctx.setLineDash([])

    let sx = landX
    let sy = landY
    let ang = Math.atan2(landY - ctrlY, landX - ctrlX)
    let landed = false

    if (profile === 'comet-bounce') {
      const b1X = cx - worldR * 0.08
      const b1Y = cy - worldR * 0.86
      const b2X = cx + worldR * 0.36
      const b2Y = cy - worldR * 0.68
      if (t < 0.4) {
        const u = t / 0.4
        const m = 1 - u
        sx = m * m * startX + 2 * m * u * ctrlX + u * u * landX
        sy = m * m * startY + 2 * m * u * ctrlY + u * u * landY
      } else if (t < 0.62) {
        const u = (t - 0.4) / 0.22
        sx = lerp(landX, b1X, u)
        sy = lerp(landY, b1Y, u) - Math.sin(u * Math.PI) * worldR * 0.55
      } else if (t < 0.78) {
        const u = (t - 0.62) / 0.16
        sx = lerp(b1X, b2X, u)
        sy = lerp(b1Y, b2Y, u) - Math.sin(u * Math.PI) * worldR * 0.26
      } else {
        sx = b2X
        sy = b2Y
        landed = true
      }

      // Draw bounce arcs once passed
      if (t >= 0.4) {
        ctx.strokeStyle = 'rgba(52, 211, 153, 0.55)'
        ctx.lineWidth = 1.3
        ctx.beginPath()
        ctx.moveTo(landX, landY)
        ctx.quadraticCurveTo((landX + b1X) / 2, (landY + b1Y) / 2 - worldR * 0.9, b1X, b1Y)
        if (t >= 0.62) {
          ctx.quadraticCurveTo((b1X + b2X) / 2, (b1Y + b2Y) / 2 - worldR * 0.42, b2X, b2Y)
        }
        ctx.stroke()
      }
    } else {
      const landT = profile === 'atmo-entry' ? 0.82 : 0.78
      if (t < landT) {
        const u = easeOutCubic(t / landT)
        const m = 1 - u
        sx = m * m * startX + 2 * m * u * ctrlX + u * u * landX
        sy = m * m * startY + 2 * m * u * ctrlY + u * u * landY
        const tx = 2 * m * (ctrlX - startX) + 2 * u * (landX - ctrlX)
        const ty = 2 * m * (ctrlY - startY) + 2 * u * (landY - ctrlY)
        ang = Math.atan2(ty, tx)

        if (profile === 'atmo-entry' && t > 0.12 && t < 0.46) {
          // Entry heating plasma bow shock
          const pLen = 28 * scale
          drawPlume(
            ctx,
            sx,
            sy,
            -Math.cos(ang),
            -Math.sin(ang),
            pLen,
            8 * scale,
            'rgba(255,250,235,0.95)',
            'rgba(249,115,22,0.85)'
          )
        } else if (profile === 'atmo-entry' && t >= 0.46 && t < 0.72) {
          // Parachute canopy above capsule
          ctx.save()
          ctx.translate(sx, sy)
          ctx.strokeStyle = 'rgba(226, 232, 240, 0.65)'
          ctx.lineWidth = 0.9
          ctx.beginPath()
          ctx.moveTo(0, 0)
          ctx.lineTo(-9 * scale, -18 * scale)
          ctx.moveTo(0, 0)
          ctx.lineTo(9 * scale, -18 * scale)
          ctx.stroke()
          ctx.fillStyle = 'rgba(248, 113, 113, 0.9)'
          ctx.beginPath()
          ctx.arc(0, -18 * scale, 10 * scale, Math.PI, 0)
          ctx.closePath()
          ctx.fill()
          ctx.restore()
        } else if (t > 0.42) {
          // Retro-braking thruster plume opposing motion
          drawPlume(
            ctx,
            sx,
            sy,
            Math.cos(ang),
            Math.sin(ang),
            20 * scale,
            5 * scale,
            'rgba(255,250,220,0.92)',
            'rgba(56,189,248,0.75)'
          )
        }
      } else {
        sx = landX
        sy = landY
        landed = true
      }
    }

    if (landed) {
      // Touchdown dust ring + steady surface telemetry beacon
      const pulse = ((t * 4) % 1)
      ctx.strokeStyle = `${state.accent}${Math.round((1 - pulse) * 180)
        .toString(16)
        .padStart(2, '0')}`
      ctx.lineWidth = 1.5
      ctx.beginPath()
      ctx.arc(sx, sy, (6 + pulse * 24) * scale, 0, Math.PI * 2)
      ctx.stroke()
    }

    drawCraftMarker(ctx, sx, sy, ang, state.accent, craftPlate, Math.max(0.8, scale * 0.85))
  }

  ctx.restore()
  return state
}
