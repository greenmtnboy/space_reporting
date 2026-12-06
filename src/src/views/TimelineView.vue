<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import EventStageCanvas from '../components/EventStageCanvas.vue'
import {
  useCosmicData,
  type EventKind,
  type HistoricEvent,
} from '../composables/useCosmicData'

const route = useRoute()
const router = useRouter()
const { loading, error, events, bodyBySlug, loadAllCosmicData } = useCosmicData()

const ERAS = ['2020s', '2010s', '2000s', '1990s', '1980s', '1970s', '1960s', '1950s', 'Pre-1950']

const kindFilter = ref<'all' | EventKind>('all')
const animatedOnly = ref(false)
const newestFirst = ref(true)
const searchQuery = ref('')
const bodyFilterSlug = ref<string | null>(null)
const windowStart = ref(0)
const activeEra = ref<string | null>(null)
const visibleCount = ref(28)

const feedScrollRef = ref<HTMLElement | null>(null)
const sentinelRef = ref<HTMLElement | null>(null)
let sentinelObserver: IntersectionObserver | null = null

const kindLabels: Record<EventKind, string> = {
  landing: 'Landing',
  collision: 'Collision / Impact',
  insertion: 'Orbital Insertion',
  flyby: 'Planetary Flyby',
  launch: 'Launch',
  rollup: 'Annual Launch Summary',
  book: 'Sci-Fi Book',
}

const activeBodyFilter = computed(() => {
  if (!bodyFilterSlug.value) return null
  return bodyBySlug.value.get(bodyFilterSlug.value) || null
})

const filteredEvents = computed<HistoricEvent[]>(() => {
  const q = searchQuery.value.trim().toLowerCase()
  const bf = bodyFilterSlug.value
  let out = events.value.filter((ev) => {
    if (kindFilter.value !== 'all' && ev.kind !== kindFilter.value) return false
    if (animatedOnly.value && !ev.hasAnimation) return false
    if (bf) {
      const matchesDirect = ev.bodySlug === bf
      const matchesBook = Boolean(ev.relatedBodies?.some((b) => b.slug === bf))
      if (!matchesDirect && !matchesBook) return false
    }
    if (q) {
      const hay = `${ev.title} ${ev.subtitle} ${ev.summary} ${ev.bodyName} ${ev.owner || ''} ${ev.date}`.toLowerCase()
      if (!hay.includes(q)) return false
    }
    return true
  })

  if (!newestFirst.value) {
    out = [...out].reverse()
  }
  return out
})

const visibleEvents = computed(() =>
  filteredEvents.value.slice(windowStart.value, windowStart.value + visibleCount.value)
)

const remainingAfterWindow = computed(() =>
  Math.max(0, filteredEvents.value.length - (windowStart.value + visibleCount.value))
)

const eraCounts = computed(() => {
  const map = new Map<string, number>()
  for (const ev of filteredEvents.value) {
    map.set(ev.era, (map.get(ev.era) || 0) + 1)
  }
  return map
})

const displayEras = computed(() => (newestFirst.value ? ERAS : [...ERAS].reverse()))

function showYearDivider(idx: number): boolean {
  if (idx === 0) return true
  return visibleEvents.value[idx].year !== visibleEvents.value[idx - 1].year
}

function loadMore() {
  if (remainingAfterWindow.value > 0) {
    visibleCount.value = Math.min(filteredEvents.value.length - windowStart.value, visibleCount.value + 28)
  }
}

function loadNewerAbove() {
  if (windowStart.value <= 0) return
  const step = Math.min(28, windowStart.value)
  windowStart.value -= step
  visibleCount.value += step
  if (windowStart.value === 0) activeEra.value = null
}

function jumpToTop() {
  windowStart.value = 0
  visibleCount.value = 28
  activeEra.value = null
  feedScrollRef.value?.scrollTo({ top: 0, behavior: 'smooth' })
}

async function jumpToEra(era: string) {
  const targetIdx = filteredEvents.value.findIndex((ev) => ev.era === era)
  if (targetIdx < 0) return
  // Window directly to the chosen decade instead of mounting hundreds of earlier cards
  windowStart.value = targetIdx
  visibleCount.value = 28
  activeEra.value = era
  await nextTick()
  feedScrollRef.value?.scrollTo({ top: 0, behavior: 'smooth' })
}

function openEventInExplorer(ev: HistoricEvent) {
  router.push({ name: 'cosmos', query: { event: ev.id } })
}

function travelToWorld(slug: string) {
  router.push({ name: 'cosmos', query: { body: slug } })
}

function setWorldFilter(slug: string | null) {
  bodyFilterSlug.value = slug
  router.replace({ query: slug ? { body: slug } : {} })
}

function compendiumLink(path: string): string {
  if (typeof window !== 'undefined' && window.location.hostname.endsWith('compendium.space')) {
    return path
  }
  return `https://compendium.space${path}`
}

watch([kindFilter, animatedOnly, newestFirst, searchQuery, bodyFilterSlug], () => {
  windowStart.value = 0
  activeEra.value = null
  visibleCount.value = 28
  feedScrollRef.value?.scrollTo({ top: 0 })
})

watch(
  () => route.query.body,
  (val) => {
    bodyFilterSlug.value = typeof val === 'string' && val ? val : null
  },
  { immediate: true }
)

onMounted(async () => {
  await loadAllCosmicData()
  if (sentinelRef.value && typeof IntersectionObserver !== 'undefined') {
    sentinelObserver = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) loadMore()
      },
      { root: feedScrollRef.value, rootMargin: '420px' }
    )
    sentinelObserver.observe(sentinelRef.value)
  }
})

onUnmounted(() => {
  sentinelObserver?.disconnect()
})
</script>

<template>
  <div class="timeline-view" data-testid="timeline-view">
    <!-- Sticky Header & Filter Controls -->
    <header class="timeline-header">
      <div class="header-top">
        <div>
          <div class="eyebrow">SPACEFLIGHT &amp; SCIENCE FICTION CHRONICLE</div>
          <h1 class="page-title">Historic Timeline</h1>
        </div>
        <div class="header-right">
          <span class="count-readout">
            {{ filteredEvents.length.toLocaleString() }} milestones
          </span>
          <button
            type="button"
            class="order-btn"
            @click="newestFirst = !newestFirst"
          >
            {{ newestFirst ? 'Newest First ↓' : 'Oldest First ↑' }}
          </button>
          <button
            type="button"
            class="explorer-jump-btn"
            @click="router.push({ name: 'cosmos' })"
          >
            Cosmic Explorer →
          </button>
        </div>
      </div>

      <div class="controls-bar">
        <div class="search-box">
          <input
            v-model="searchQuery"
            type="text"
            placeholder="Search Apollo, 67P, Tempel 1, Phobos, Clarke, Mars…"
            class="timeline-search"
            data-testid="timeline-search-input"
          />
          <button v-if="searchQuery" type="button" class="clear-btn" @click="searchQuery = ''">×</button>
        </div>

        <div class="filter-pills">
          <button
            v-for="pill in ([
              ['all', 'All'],
              ['landing', 'Landings'],
              ['collision', 'Collisions & Impacts'],
              ['insertion', 'Orbital Insertions'],
              ['flyby', 'Flybys'],
              ['launch', 'Launches'],
              ['rollup', 'Yearly Summaries'],
              ['book', 'Sci-Fi Books'],
            ] as const)"
            :key="pill[0]"
            type="button"
            class="filter-pill"
            :class="[`pill-${pill[0]}`, { active: kindFilter === pill[0] }]"
            @click="kindFilter = pill[0]"
          >
            {{ pill[1] }}
          </button>

          <button
            type="button"
            class="filter-pill"
            :class="{ active: animatedOnly }"
            @click="animatedOnly = !animatedOnly"
          >
            ▶ Animated Only
          </button>

          <button
            v-if="bodyFilterSlug"
            type="button"
            class="filter-pill world-active-pill"
            @click="setWorldFilter(null)"
          >
            World: {{ activeBodyFilter?.name || bodyFilterSlug }} ×
          </button>
        </div>
      </div>
    </header>

    <!-- Main Scrollable Feed + Sticky Era Jump Rail -->
    <div class="timeline-body">
      <div ref="feedScrollRef" class="feed-scroll">
        <div v-if="loading && !events.length" class="feed-status">
          Loading spaceflight events, planetary landings, and sci-fi literature…
        </div>
        <div v-else-if="error" class="feed-status err">
          {{ error }}
        </div>
        <div v-else-if="!visibleEvents.length" class="feed-status">
          No matching milestones found. Try clearing a filter.
        </div>

        <div v-else class="feed-stream">
          <div v-if="windowStart > 0" class="window-banner">
            <span>
              Jumped to <strong>{{ activeEra || visibleEvents[0]?.era }}</strong>
              ({{ windowStart.toLocaleString() }} {{ newestFirst ? 'newer' : 'earlier' }} milestones above)
            </span>
            <div class="window-banner-actions">
              <button type="button" class="card-btn" @click="loadNewerAbove">
                ↑ Load 28 Above
              </button>
              <button type="button" class="card-btn primary" @click="jumpToTop">
                ⤒ Back to {{ newestFirst ? 'Latest' : 'Start' }}
              </button>
            </div>
          </div>

          <template v-for="(ev, idx) in visibleEvents" :key="ev.id">
            <div v-if="showYearDivider(idx)" class="year-divider" :data-era="ev.era">
              <span class="year-badge">{{ ev.year }}</span>
              <span class="era-label">{{ ev.era }}</span>
              <span class="year-line" />
            </div>

            <article class="feed-card" :class="`card-${ev.kind}`" :data-era="ev.era">
              <div class="card-rail">
                <span class="rail-dot" :class="`dot-${ev.kind}`" />
              </div>

              <div class="card-content">
                <div class="card-meta-row">
                  <span class="kind-badge" :class="`badge-${ev.kind}`">{{ kindLabels[ev.kind] }}</span>
                  <span class="event-date">{{ ev.date }}</span>
                  <span v-if="ev.kind === 'launch' && ev.site" class="site-tag" :title="ev.site">
                    ◎ {{ ev.site.split(',')[0] }}
                  </span>
                  <span v-if="ev.kind === 'launch' && ev.orbitLabel" class="orbit-tag">
                    {{ ev.orbitLabel }}
                  </span>

                  <button
                    type="button"
                    class="world-link-chip"
                    @click="travelToWorld(ev.bodySlug)"
                  >
                    <img
                      v-if="ev.bodyPlateUrl"
                      :src="ev.bodyPlateUrl"
                      :alt="ev.bodyName"
                      class="mini-plate"
                      loading="lazy"
                    />
                    <span>{{ ev.bodyName }}</span>
                  </button>
                </div>

                <h2 class="card-title">{{ ev.title }}</h2>
                <div class="card-subtitle">{{ ev.subtitle }}</div>
                <p class="card-summary">{{ ev.summary }}</p>

                <!-- Yearly Orbital Launch Roll-Up Summary Grid -->
                <div v-if="ev.kind === 'rollup' && ev.rollupStats" class="rollup-box">
                  <div class="rollup-kpis">
                    <div class="rollup-kpi">
                      <span class="rk-val">{{ ev.rollupStats.orbital.toLocaleString() }}</span>
                      <span class="rk-lbl">ORBITAL FLIGHTS</span>
                    </div>
                    <div class="rollup-kpi">
                      <span class="rk-val">{{ ev.rollupStats.successRate }}%</span>
                      <span class="rk-lbl">SUCCESS RATE</span>
                    </div>
                    <div v-if="ev.rollupStats.deepSpace > 0" class="rollup-kpi">
                      <span class="rk-val">{{ ev.rollupStats.deepSpace }}</span>
                      <span class="rk-lbl">DEEP SPACE</span>
                    </div>
                    <div v-if="ev.rollupStats.payloadTons > 0" class="rollup-kpi">
                      <span class="rk-val">{{ Math.round(ev.rollupStats.payloadTons).toLocaleString() }} t</span>
                      <span class="rk-lbl">MASS TO ORBIT</span>
                    </div>
                  </div>

                  <div class="rollup-bar-track" :title="`${ev.rollupStats.successes} successful of ${ev.rollupStats.orbital}`">
                    <div
                      class="rollup-bar-fill"
                      :style="{ width: `${Math.min(100, ev.rollupStats.successRate)}%` }"
                    />
                  </div>

                  <div v-if="ev.rollupStats.topOrgs.length || ev.rollupStats.topVehicles.length" class="rollup-chips">
                    <span v-for="org in ev.rollupStats.topOrgs" :key="`o-${org.name}`" class="rollup-chip">
                      {{ org.name }} <strong>{{ org.count }}</strong>
                    </span>
                    <span v-for="veh in ev.rollupStats.topVehicles" :key="`v-${veh.name}`" class="rollup-chip veh">
                      {{ veh.name }} <strong>{{ veh.count }}</strong>
                    </span>
                  </div>
                </div>

                <!-- Embedded Live 60fps Historic Event Animation -->
                <div v-if="ev.hasAnimation" class="card-stage-wrap">
                  <EventStageCanvas
                    :event="ev"
                    :compact="true"
                    :autoplay="true"
                    @watch-in-explorer="openEventInExplorer"
                  />
                </div>

                <!-- Sci-Fi Book Referenced Solar System Worlds -->
                <div v-if="ev.kind === 'book' && ev.relatedBodies?.length" class="book-worlds">
                  <span class="book-worlds-label">TRAVEL TO WORLDS IN THIS BOOK:</span>
                  <button
                    v-for="wb in ev.relatedBodies"
                    :key="wb.slug"
                    type="button"
                    class="book-world-chip"
                    @click="travelToWorld(wb.slug)"
                  >
                    <span>{{ wb.name }}</span>
                    <span v-if="wb.mentionCount != null" class="mention-count">
                      {{ wb.mentionCount }}×
                    </span>
                  </button>
                </div>

                <div class="card-actions">
                  <button
                    v-if="ev.hasAnimation"
                    type="button"
                    class="card-btn primary"
                    @click="openEventInExplorer(ev)"
                  >
                    ▶ Watch Event in Explorer
                  </button>
                  <button
                    type="button"
                    class="card-btn"
                    @click="travelToWorld(ev.bodySlug)"
                  >
                    Travel to {{ ev.bodyName }} →
                  </button>
                  <button
                    type="button"
                    class="card-btn ghost"
                    @click="setWorldFilter(ev.bodySlug)"
                  >
                    Filter {{ ev.bodyName }}
                  </button>
                  <a
                    :href="compendiumLink(ev.compendiumPath)"
                    target="_blank"
                    rel="noopener"
                    class="card-btn ghost ext-link"
                  >
                    Dossier ↗
                  </a>
                </div>
              </div>
            </article>
          </template>

          <div ref="sentinelRef" class="feed-sentinel">
            <button
              v-if="remainingAfterWindow > 0"
              type="button"
              class="load-more-btn"
              @click="loadMore"
            >
              Load more ({{ remainingAfterWindow.toLocaleString() }} remaining)
            </button>
            <span v-else class="end-note">
              End of chronicle · {{ filteredEvents.length.toLocaleString() }} total milestones
            </span>
          </div>
        </div>
      </div>

      <!-- Sticky Era Jump Rail -->
      <nav class="era-rail" aria-label="Jump to decade">
        <div class="era-rail-title">ERA</div>
        <button
          v-for="era in displayEras"
          :key="era"
          type="button"
          class="era-btn"
          :class="{ active: activeEra === era }"
          :disabled="!eraCounts.get(era)"
          @click="jumpToEra(era)"
        >
          <span>{{ era }}</span>
          <span class="era-count">{{ eraCounts.get(era) || 0 }}</span>
        </button>
      </nav>
    </div>
  </div>
</template>

<style scoped>
.timeline-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: radial-gradient(circle at 85% 5%, rgba(14, 165, 233, 0.08), transparent 40%), #03050b;
  color: #e2e8f0;
  overflow: hidden;
}

.timeline-header {
  padding: 14px 22px 12px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  background: rgba(5, 8, 18, 0.92);
  backdrop-filter: blur(12px);
  flex-shrink: 0;
}

.header-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.eyebrow {
  font-family: var(--font-mono);
  font-size: 0.62rem;
  letter-spacing: 0.14em;
  color: #38bdf8;
}

.page-title {
  font-size: 1.35rem;
  font-weight: 600;
  color: #f8fafc;
  margin-top: 2px;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.count-readout {
  font-family: var(--font-mono);
  font-size: 0.7rem;
  color: #94a3b8;
}

.order-btn,
.explorer-jump-btn {
  padding: 6px 11px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: rgba(15, 23, 42, 0.8);
  color: #e2e8f0;
  font-family: var(--font-mono);
  font-size: 0.68rem;
  cursor: pointer;
}

.explorer-jump-btn {
  border-color: rgba(56, 189, 248, 0.45);
  background: rgba(14, 165, 233, 0.18);
  color: #7dd3fc;
}

.explorer-jump-btn:hover {
  background: rgba(14, 165, 233, 0.3);
}

.controls-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.search-box {
  position: relative;
  width: min(320px, 100%);
}

.timeline-search {
  width: 100%;
  padding: 7px 28px 7px 11px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(10, 15, 28, 0.9);
  color: #f8fafc;
  font-size: 0.8rem;
  outline: none;
}

.timeline-search:focus {
  border-color: #38bdf8;
}

.clear-btn {
  position: absolute;
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  background: none;
  border: none;
  color: #94a3b8;
  cursor: pointer;
  font-size: 1rem;
}

.filter-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.filter-pill {
  padding: 5px 10px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.2);
  background: rgba(15, 23, 42, 0.65);
  color: #94a3b8;
  font-family: var(--font-mono);
  font-size: 0.66rem;
  cursor: pointer;
  transition: all 0.14s ease;
}

.filter-pill:hover {
  color: #f1f5f9;
  border-color: rgba(148, 163, 184, 0.45);
}

.filter-pill.active {
  background: rgba(14, 165, 233, 0.22);
  border-color: rgba(56, 189, 248, 0.55);
  color: #e0f2fe;
}

.world-active-pill {
  border-color: rgba(52, 211, 153, 0.5);
  background: rgba(16, 185, 129, 0.18);
  color: #a7f3d0;
}

.timeline-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.feed-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 20px 24px 60px;
}

.feed-status {
  max-width: 720px;
  margin: 48px auto;
  text-align: center;
  font-family: var(--font-mono);
  color: #94a3b8;
}

.feed-status.err {
  color: #f87171;
}

.feed-stream {
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.window-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid rgba(56, 189, 248, 0.32);
  background: rgba(14, 165, 233, 0.1);
  font-family: var(--font-mono);
  font-size: 0.7rem;
  color: #bae6fd;
}

.window-banner-actions {
  display: flex;
  gap: 6px;
}

.year-divider {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
}

.year-badge {
  padding: 3px 10px;
  border-radius: 6px;
  background: rgba(14, 165, 233, 0.16);
  border: 1px solid rgba(56, 189, 248, 0.38);
  color: #7dd3fc;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 600;
}

.era-label {
  font-family: var(--font-mono);
  font-size: 0.65rem;
  letter-spacing: 0.1em;
  color: #64748b;
  text-transform: uppercase;
}

.year-line {
  flex: 1;
  height: 1px;
  background: linear-gradient(to right, rgba(148, 163, 184, 0.25), transparent);
}

.feed-card {
  display: flex;
  gap: 14px;
  padding: 16px 18px;
  border-radius: 14px;
  border: 1px solid rgba(148, 163, 184, 0.14);
  background: rgba(8, 12, 24, 0.82);
  transition: border-color 0.15s ease;
}

.feed-card:hover {
  border-color: rgba(148, 163, 184, 0.3);
}

.card-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding-top: 4px;
}

.rail-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}

.dot-landing { background: #34d399; box-shadow: 0 0 10px rgba(52, 211, 153, 0.6); }
.dot-collision { background: #f97316; box-shadow: 0 0 10px rgba(249, 115, 22, 0.6); }
.dot-insertion { background: #a78bfa; box-shadow: 0 0 10px rgba(167, 139, 250, 0.6); }
.dot-flyby { background: #22d3ee; box-shadow: 0 0 10px rgba(34, 211, 238, 0.6); }
.dot-launch { background: #38bdf8; box-shadow: 0 0 10px rgba(56, 189, 248, 0.6); }
.dot-rollup { background: #94a3b8; box-shadow: 0 0 8px rgba(148, 163, 184, 0.45); }
.dot-book { background: #f472b6; box-shadow: 0 0 10px rgba(244, 114, 182, 0.55); }

.card-content {
  flex: 1;
  min-width: 0;
}

.card-meta-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.kind-badge {
  padding: 2px 8px;
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 0.6rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.badge-landing { background: rgba(16, 185, 129, 0.18); color: #6ee7b7; border: 1px solid rgba(52, 211, 153, 0.35); }
.badge-collision { background: rgba(249, 115, 22, 0.18); color: #fdba74; border: 1px solid rgba(251, 146, 60, 0.4); }
.badge-insertion { background: rgba(139, 92, 246, 0.18); color: #ddd6fe; border: 1px solid rgba(167, 139, 250, 0.35); }
.badge-flyby { background: rgba(6, 182, 212, 0.18); color: #67e8f9; border: 1px solid rgba(34, 211, 238, 0.4); }
.badge-launch { background: rgba(14, 165, 233, 0.18); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.35); }
.badge-rollup { background: rgba(100, 116, 139, 0.2); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.35); }
.badge-book { background: rgba(236, 72, 153, 0.16); color: #f9a8d4; border: 1px solid rgba(244, 114, 182, 0.35); }

.card-rollup {
  background: rgba(12, 18, 34, 0.72);
  border-style: dashed;
  border-color: rgba(148, 163, 184, 0.24);
}

.rollup-box {
  margin-top: 12px;
  padding: 12px 14px;
  border-radius: 10px;
  background: rgba(4, 8, 18, 0.65);
  border: 1px solid rgba(148, 163, 184, 0.14);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rollup-kpis {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
}

.rollup-kpi {
  display: flex;
  flex-direction: column;
}

.rk-val {
  font-family: var(--font-mono);
  font-size: 1.05rem;
  font-weight: 600;
  color: #f8fafc;
}

.rk-lbl {
  font-family: var(--font-mono);
  font-size: 0.56rem;
  letter-spacing: 0.1em;
  color: #64748b;
}

.rollup-bar-track {
  height: 5px;
  border-radius: 999px;
  background: rgba(239, 68, 68, 0.35);
  overflow: hidden;
}

.rollup-bar-fill {
  height: 100%;
  background: linear-gradient(to right, #10b981, #38bdf8);
  border-radius: 999px;
}

.rollup-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.rollup-chip {
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(30, 41, 59, 0.65);
  border: 1px solid rgba(148, 163, 184, 0.18);
  font-family: var(--font-mono);
  font-size: 0.64rem;
  color: #cbd5e1;
}

.rollup-chip.veh {
  border-color: rgba(56, 189, 248, 0.25);
  color: #bae6fd;
}

.rollup-chip strong {
  color: #f8fafc;
  margin-left: 3px;
}

.event-date {
  font-family: var(--font-mono);
  font-size: 0.7rem;
  color: #94a3b8;
}

.site-tag {
  padding: 2px 7px;
  border-radius: 6px;
  background: rgba(251, 191, 36, 0.1);
  border: 1px solid rgba(251, 191, 36, 0.28);
  color: #fde68a;
  font-family: var(--font-mono);
  font-size: 0.62rem;
  max-width: 220px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.orbit-tag {
  padding: 2px 7px;
  border-radius: 6px;
  background: rgba(56, 189, 248, 0.1);
  border: 1px solid rgba(56, 189, 248, 0.28);
  color: #bae6fd;
  font-family: var(--font-mono);
  font-size: 0.6rem;
  letter-spacing: 0.04em;
}

.world-link-chip {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(15, 23, 42, 0.75);
  color: #e2e8f0;
  font-family: var(--font-mono);
  font-size: 0.65rem;
  cursor: pointer;
}

.world-link-chip:hover {
  border-color: #38bdf8;
  color: #7dd3fc;
}

.mini-plate {
  width: 16px;
  height: 16px;
  object-fit: contain;
}

.card-title {
  font-size: 1.08rem;
  font-weight: 600;
  color: #f8fafc;
  margin-top: 7px;
}

.card-subtitle {
  font-family: var(--font-mono);
  font-size: 0.68rem;
  color: #94a3b8;
  margin-top: 2px;
}

.card-summary {
  font-size: 0.84rem;
  line-height: 1.5;
  color: #cbd5e1;
  margin-top: 8px;
}

.card-stage-wrap {
  margin-top: 12px;
}

.book-worlds {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid rgba(148, 163, 184, 0.1);
}

.book-worlds-label {
  font-family: var(--font-mono);
  font-size: 0.58rem;
  letter-spacing: 0.1em;
  color: #64748b;
  margin-right: 4px;
}

.book-world-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid rgba(244, 114, 182, 0.3);
  background: rgba(236, 72, 153, 0.1);
  color: #fbcfe8;
  font-size: 0.72rem;
  cursor: pointer;
}

.book-world-chip:hover {
  border-color: #f472b6;
  background: rgba(236, 72, 153, 0.22);
}

.mention-count {
  font-family: var(--font-mono);
  font-size: 0.62rem;
  opacity: 0.78;
}

.card-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 12px;
}

.card-btn {
  padding: 5px 10px;
  border-radius: 7px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: rgba(15, 23, 42, 0.8);
  color: #cbd5e1;
  font-family: var(--font-mono);
  font-size: 0.66rem;
  cursor: pointer;
  text-decoration: none;
}

.card-btn:hover {
  border-color: #38bdf8;
  color: #f0f9ff;
}

.card-btn.primary {
  border-color: rgba(56, 189, 248, 0.45);
  background: rgba(14, 165, 233, 0.18);
  color: #7dd3fc;
}

.card-btn.ghost {
  background: transparent;
  border-color: rgba(148, 163, 184, 0.16);
  color: #94a3b8;
}

.feed-sentinel {
  display: flex;
  justify-content: center;
  padding: 20px 0;
}

.load-more-btn {
  padding: 8px 18px;
  border-radius: 8px;
  border: 1px solid rgba(56, 189, 248, 0.4);
  background: rgba(14, 165, 233, 0.14);
  color: #7dd3fc;
  font-family: var(--font-mono);
  font-size: 0.72rem;
  cursor: pointer;
}

.end-note {
  font-family: var(--font-mono);
  font-size: 0.68rem;
  color: #64748b;
}

/* Sticky Era Rail */
.era-rail {
  width: 112px;
  flex-shrink: 0;
  border-left: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(5, 8, 18, 0.65);
  padding: 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  overflow-y: auto;
}

.era-rail-title {
  font-family: var(--font-mono);
  font-size: 0.6rem;
  letter-spacing: 0.14em;
  color: #64748b;
  padding: 0 6px 6px;
}

.era-btn {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: #cbd5e1;
  font-family: var(--font-mono);
  font-size: 0.66rem;
  cursor: pointer;
}

.era-btn:hover:not(:disabled),
.era-btn.active {
  background: rgba(14, 165, 233, 0.16);
  border-color: rgba(56, 189, 248, 0.35);
  color: #f0f9ff;
}

.era-btn:disabled {
  opacity: 0.3;
  cursor: default;
}

.era-count {
  font-size: 0.58rem;
  color: #64748b;
}

@media (max-width: 768px) {
  .era-rail {
    display: none;
  }

  .feed-scroll {
    padding: 14px 12px 48px;
  }

  .timeline-header {
    padding: 12px 14px;
  }
}
</style>
