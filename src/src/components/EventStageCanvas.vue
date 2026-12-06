<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import type { HistoricEvent } from '../composables/useCosmicData'
import { getEventFrameState, renderEventFrame, type EventFrameState } from '../utils/eventAnimations'

const props = withDefaults(
  defineProps<{
    event: HistoricEvent
    compact?: boolean
    autoplay?: boolean
    durationMs?: number
  }>(),
  {
    compact: true,
    autoplay: true,
    durationMs: 11000,
  }
)

const emit = defineEmits<{
  watchInExplorer: [event: HistoricEvent]
}>()

const containerRef = ref<HTMLElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const isPlaying = ref(props.autoplay)
const isVisible = ref(typeof IntersectionObserver === 'undefined')
const progress = ref(0.18)
const frameState = ref<EventFrameState>(
  getEventFrameState(props.event.animationProfile, 0.18, props.event.orbitRegime || null, props.event.vehicle || null)
)

let rafId = 0
let lastTs = 0
let observer: IntersectionObserver | null = null
let resizeObs: ResizeObserver | null = null

function startLoop() {
  if (rafId || !isVisible.value || !isPlaying.value) return
  lastTs = 0
  rafId = requestAnimationFrame(tick)
}

function stopLoop() {
  if (!rafId) return
  cancelAnimationFrame(rafId)
  rafId = 0
}

function draw() {
  if (!isVisible.value) return
  const canvas = canvasRef.value
  const wrap = containerRef.value
  if (!canvas || !wrap) return
  const rect = wrap.getBoundingClientRect()
  if (rect.width < 10 || rect.height < 10) return

  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  const targetW = Math.round(rect.width * dpr)
  const targetH = Math.round(rect.height * dpr)
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW
    canvas.height = targetH
  }
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  frameState.value = renderEventFrame(ctx, rect.width, rect.height, props.event, progress.value, {
    compact: props.compact,
  })
}

function tick(ts: number) {
  rafId = 0
  if (!isVisible.value || !isPlaying.value) return
  if (!lastTs) lastTs = ts
  const dt = Math.min(ts - lastTs, 80)
  lastTs = ts

  progress.value = (progress.value + dt / props.durationMs) % 1
  draw()
  rafId = requestAnimationFrame(tick)
}

function togglePlay() {
  isPlaying.value = !isPlaying.value
  if (isPlaying.value) {
    draw()
    startLoop()
  } else {
    stopLoop()
    draw()
  }
}

function seek(e: MouseEvent) {
  const target = e.currentTarget as HTMLElement
  const rect = target.getBoundingClientRect()
  progress.value = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
  draw()
}

watch(
  () => props.event.id,
  () => {
    progress.value = 0.08
    draw()
  }
)

onMounted(() => {
  if (containerRef.value && typeof IntersectionObserver !== 'undefined') {
    observer = new IntersectionObserver(
      (entries) => {
        const nowVisible = entries.some((e) => e.isIntersecting)
        isVisible.value = nowVisible
        if (nowVisible) {
          draw()
          startLoop()
        } else {
          stopLoop()
        }
      },
      { threshold: 0.05 }
    )
    observer.observe(containerRef.value)
  } else {
    draw()
    startLoop()
  }
  if (containerRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObs = new ResizeObserver(() => draw())
    resizeObs.observe(containerRef.value)
  }
})

onUnmounted(() => {
  stopLoop()
  observer?.disconnect()
  resizeObs?.disconnect()
})
</script>

<template>
  <div ref="containerRef" class="event-stage" :class="{ compact }">
    <canvas ref="canvasRef" class="event-stage-canvas" />

    <div class="stage-top-hud">
      <span class="phase-pill" :style="{ borderColor: `${frameState.accent}66`, color: frameState.accent }">
        <span class="phase-dot" :style="{ backgroundColor: frameState.accent }" />
        {{ frameState.phase }}
      </span>
      <span class="clock-readout">{{ frameState.missionClock }}</span>
    </div>

    <div class="stage-bottom-hud">
      <div class="stage-telemetry">
        <span class="sim-tag">{{ frameState.simBadge }}</span>
        <span>{{ frameState.altitudeLabel }}</span>
        <span>{{ frameState.velocityLabel }}</span>
        <span v-if="frameState.extraLabel">{{ frameState.extraLabel }}</span>
      </div>

      <div class="stage-controls">
        <button class="stage-btn" type="button" :title="isPlaying ? 'Pause' : 'Play'" @click.stop="togglePlay">
          {{ isPlaying ? '❚❚' : '▶' }}
        </button>
        <div class="stage-scrubber" @click.stop="seek">
          <div
            class="stage-scrubber-fill"
            :style="{ width: `${(progress * 100).toFixed(1)}%`, backgroundColor: frameState.accent }"
          />
        </div>
        <button
          class="stage-watch-btn"
          type="button"
          @click.stop="emit('watchInExplorer', event)"
        >
          Watch in Explorer →
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.event-stage {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid rgba(148, 163, 184, 0.16);
  background: #02040a;
}

.event-stage-canvas {
  display: block;
  width: 100%;
  height: 100%;
}

.stage-top-hud {
  position: absolute;
  top: 10px;
  left: 10px;
  right: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  pointer-events: none;
}

.phase-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border-radius: 999px;
  background: rgba(2, 6, 16, 0.78);
  border: 1px solid rgba(56, 189, 248, 0.35);
  font-family: var(--font-mono);
  font-size: 0.64rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  backdrop-filter: blur(6px);
}

.phase-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.clock-readout {
  padding: 3px 7px;
  border-radius: 6px;
  background: rgba(2, 6, 16, 0.75);
  border: 1px solid rgba(148, 163, 184, 0.16);
  font-family: var(--font-mono);
  font-size: 0.66rem;
  color: #cbd5e1;
  letter-spacing: 0.06em;
}

.stage-bottom-hud {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  padding: 18px 10px 9px;
  background: linear-gradient(to top, rgba(2, 4, 10, 0.92), rgba(2, 4, 10, 0.45) 60%, transparent);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.stage-telemetry {
  display: flex;
  align-items: center;
  gap: 12px;
  font-family: var(--font-mono);
  font-size: 0.62rem;
  letter-spacing: 0.08em;
  color: #94a3b8;
}

.sim-tag {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  color: #64748b;
  font-size: 0.54rem;
  letter-spacing: 0.1em;
}

.stage-controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.stage-btn {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: rgba(15, 23, 42, 0.85);
  color: #e2e8f0;
  font-size: 0.65rem;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.stage-btn:hover {
  border-color: #38bdf8;
  color: #38bdf8;
}

.stage-scrubber {
  flex: 1;
  height: 6px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.22);
  cursor: pointer;
  overflow: hidden;
}

.stage-scrubber-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 60ms linear;
}

.stage-watch-btn {
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid rgba(56, 189, 248, 0.38);
  background: rgba(14, 165, 233, 0.16);
  color: #7dd3fc;
  font-family: var(--font-mono);
  font-size: 0.64rem;
  letter-spacing: 0.04em;
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.15s ease;
}

.stage-watch-btn:hover {
  background: rgba(14, 165, 233, 0.3);
  border-color: #38bdf8;
  color: #f0f9ff;
}
</style>
