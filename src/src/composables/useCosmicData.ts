import { ref, shallowRef } from 'vue'

export const GCS_WEBSITE_BASE =
  'https://storage.googleapis.com/trilogy_public_models/space/website/v1'
export const GCS_MESHES_BASE =
  'https://storage.googleapis.com/trilogy_public_models/space/meshes/v1'

export type EventKind = 'landing' | 'collision' | 'insertion' | 'flyby' | 'launch' | 'rollup' | 'book'

export type AnimationProfile =
  | 'vacuum-landing'
  | 'atmo-entry'
  | 'comet-bounce'
  | 'kinetic-impact'
  | 'atmo-plunge'
  | 'orbit-capture'
  | 'flyby-pass'
  | 'orbital-launch'

export interface LanderRecord {
  jcat: string
  name: string
  owner_code: string | null
  owner_name: string | null
  state: string | null
  longitude: number | null
  latitude: number | null
  lander_type: string
  lander_type_label: string
  status: string | null
  launch_date: string | null
  land_date: string | null
  off_date: string | null
  duration_days: number | null
  landing_site: string | null
  comment: string | null
}

export interface BookBodyRef {
  body_id: string
  slug: string
  name: string
  category: string
  relationship: string
  mention_count: number | null
  page_count: number | null
  confidence: number | null
  in_title: boolean
}

export interface CosmicBook {
  slug: string
  title: string
  author: string
  pubYear: number | null
  firstPubYear?: number | null
  editionYear?: number | null
  totalMentions: number | null
  primaryBodySlug: string | null
  primaryBodyName: string | null
  source: string
  hathitrustUrl: string | null
  bodies: BookBodyRef[]
}

export interface CosmicMoonRef {
  name: string
  slug: string | null
  radius_km: number | null
  orb_period_days: number | null
  lander_count: number
}

export interface CosmicBody {
  slug: string
  kind: 'world' | 'spacecraft'
  name: string
  altName: string | null
  category: string
  worldType: string
  primaryBody: string | null
  primarySlug: string | null
  radiusKm: number | null
  massKg: number | null
  semiMajorAxisAu: number | null
  semiMajorAxisKm: number | null
  eccentricity: number | null
  inclinationDeg: number | null
  orbPeriodDays: number | null
  rotPeriodDays: number | null
  spkid: number | null
  hasRings: boolean
  isStar: boolean
  inGcat: boolean
  inDamit: boolean
  plateUrl: string | null
  landerCount: number
  deepSpaceCount: number
  bookCount: number
  moons: CosmicMoonRef[]
  landers: LanderRecord[]
  books: CosmicBook[]
  metaLine: string
  compendiumPath: string
  // Spacecraft-specific metadata
  launchDate?: string | null
  vehicleName?: string | null
  siteName?: string | null
  ownerName?: string | null
  orbitRegimeLabel?: string | null
}

export type LaunchOrbitRegime = 'leo' | 'meo' | 'geo' | 'lunar' | 'deep-space'

export interface HistoricEvent {
  id: string
  kind: EventKind
  date: string
  year: number
  sortKey: number
  era: string
  title: string
  subtitle: string
  summary: string
  bodySlug: string
  bodyName: string
  bodyCategory: string
  bodyPlateUrl: string | null
  craftPlateUrl: string | null
  rocketPlateUrl?: string | null
  hasRings: boolean
  atmosphereColor: string | null
  owner: string | null
  site: string | null
  vehicle: string | null
  orbitRegime?: LaunchOrbitRegime | null
  orbitLabel?: string | null
  sourceLabel?: string | null
  animationProfile: AnimationProfile
  hasAnimation: boolean
  featured: boolean
  compendiumPath: string
  hathitrustUrl?: string | null
  mentionCount?: number | null
  author?: string | null
  relatedBodies?: Array<{
    slug: string
    name: string
    mentionCount: number | null
    relationship: string
  }>
  rollupStats?: {
    orbital: number
    successes: number
    successRate: number
    deepSpace: number
    payloadTons: number
    featuredCount: number
    otherFlights: number
    topOrgs: Array<{ name: string; count: number }>
    topVehicles: Array<{ name: string; slug: string | null; count: number }>
  }
}

const ATMOSPHERE_COLORS: Record<string, string> = {
  earth: '#38bdf8',
  mars: '#ea8c55',
  venus: '#eab308',
  titan: '#d99b43',
  jupiter: '#d4a373',
  saturn: '#e6c280',
  uranus: '#7dd3fc',
  neptune: '#60a5fa',
}

const GAS_GIANTS = new Set(['jupiter', 'saturn', 'uranus', 'neptune'])

// Explicitly sourced landmark deep-space encounters (verified NASA / ESA dates & encounter types).
// Launches in objects.json link to their target world directly; separate encounter cards are only
// emitted when the encounter date and type (flyby vs. orbital insertion) are explicitly sourced.
interface SourcedEncounter {
  id: string
  kind: 'flyby' | 'insertion'
  date: string
  title: string
  craftSlug: string
  bodySlug: string
  owner: string
  summary: string
  sourceLabel: string
}

export const SOURCED_DEEP_SPACE_ENCOUNTERS: SourcedEncounter[] = [
  {
    id: 'flyby-neptune-voyager-2-1989-08-25',
    kind: 'flyby',
    date: '1989-08-25',
    title: 'Voyager 2 — Neptune Closest Approach Flyby',
    craftSlug: 'voyager-2',
    bodySlug: 'neptune',
    owner: 'NASA / JPL',
    summary: 'Closest approach 4,950 km above Neptune’s north pole, followed by a Triton flyby — the only spacecraft visit to Neptune.',
    sourceLabel: 'NASA Science (Voyager 2)',
  },
  {
    id: 'flyby-uranus-voyager-2-1986-01-24',
    kind: 'flyby',
    date: '1986-01-24',
    title: 'Voyager 2 — Uranus Closest Approach Flyby',
    craftSlug: 'voyager-2',
    bodySlug: 'uranus',
    owner: 'NASA / JPL',
    summary: 'Passed within 81,500 km of Uranus’s cloud tops, discovering 11 moons and two new rings.',
    sourceLabel: 'NASA Science (Voyager 2)',
  },
  {
    id: 'flyby-saturn-voyager-1-1980-11-12',
    kind: 'flyby',
    date: '1980-11-12',
    title: 'Voyager 1 — Saturn & Titan Flyby',
    craftSlug: 'voyager-1',
    bodySlug: 'saturn',
    owner: 'NASA / JPL',
    summary: 'Close flyby of Saturn and Titan’s dense nitrogen-methane atmosphere before departing the ecliptic plane.',
    sourceLabel: 'NASA Science (Voyager 1)',
  },
  {
    id: 'flyby-pluto-new-horizons-2015-07-14',
    kind: 'flyby',
    date: '2015-07-14',
    title: 'New Horizons — Pluto System Flyby',
    craftSlug: 'new-horizons',
    bodySlug: 'pluto',
    owner: 'NASA / JHUAPL',
    summary: 'Passed 12,500 km above Pluto’s surface at 13.78 km/s, revealing Sputnik Planitia and Charon in high resolution.',
    sourceLabel: 'NASA Science (New Horizons)',
  },
  {
    id: 'flyby-arrokoth-new-horizons-2019-01-01',
    kind: 'flyby',
    date: '2019-01-01',
    title: 'New Horizons — Arrokoth Kuiper Belt Flyby',
    craftSlug: 'new-horizons',
    bodySlug: 'arrokoth',
    owner: 'NASA / JHUAPL',
    summary: 'Passed 3,500 km from contact-binary Kuiper Belt object 486958 Arrokoth — the farthest world ever explored up close.',
    sourceLabel: 'NASA Science (New Horizons)',
  },
  {
    id: 'insertion-jupiter-galileo-1995-12-07',
    kind: 'insertion',
    date: '1995-12-07',
    title: 'Galileo — Jupiter Orbit Insertion',
    craftSlug: 'galileo',
    bodySlug: 'jupiter',
    owner: 'NASA / JPL',
    summary: '49-minute main engine burn captured Galileo into the first-ever orbit around Jupiter on the same day its atmospheric probe entered.',
    sourceLabel: 'NASA Science (Galileo)',
  },
  {
    id: 'insertion-saturn-cassini-2004-07-01',
    kind: 'insertion',
    date: '2004-07-01',
    title: 'Cassini — Saturn Orbit Insertion',
    craftSlug: 'cassini',
    bodySlug: 'saturn',
    owner: 'NASA / ESA / ASI',
    summary: '96-minute main engine burn through the ring plane captured Cassini into a 13-year orbital tour of Saturn, Titan, and Enceladus.',
    sourceLabel: 'NASA Science (Cassini)',
  },
  {
    id: 'insertion-mars-mro-2006-03-10',
    kind: 'insertion',
    date: '2006-03-10',
    title: 'Mars Reconnaissance Orbiter — Mars Orbit Insertion',
    craftSlug: 'mro',
    bodySlug: 'mars',
    owner: 'NASA / JPL',
    summary: '27-minute main engine burn captured MRO into Mars orbit before aerobraking into its HiRISE mapping orbit.',
    sourceLabel: 'NASA Science (MRO)',
  },
  {
    id: 'insertion-mercury-messenger-2011-03-18',
    kind: 'insertion',
    date: '2011-03-18',
    title: 'MESSENGER — Mercury Orbit Insertion',
    craftSlug: 'messenger',
    bodySlug: 'mercury',
    owner: 'NASA / JHUAPL',
    summary: '15-minute burn captured MESSENGER into the first-ever orbit around Mercury after three Mercury flybys.',
    sourceLabel: 'NASA Science (MESSENGER)',
  },
  {
    id: 'insertion-67p-rosetta-2014-08-06',
    kind: 'insertion',
    date: '2014-08-06',
    title: 'Rosetta — Comet 67P Rendezvous & Orbit Arrival',
    craftSlug: 'rosetta',
    bodySlug: '67p-churyumov-gerasimenko',
    owner: 'ESA',
    summary: 'Became the first spacecraft to rendezvous with and escort a comet nucleus in close orbit prior to deploying Philae.',
    sourceLabel: 'ESA (Rosetta)',
  },
  {
    id: 'insertion-ceres-dawn-2015-03-06',
    kind: 'insertion',
    date: '2015-03-06',
    title: 'Dawn — Ceres Orbit Insertion',
    craftSlug: 'dawn',
    bodySlug: 'ceres',
    owner: 'NASA / JPL',
    summary: 'Gentle ion-propulsion capture made Dawn the first spacecraft to orbit a dwarf planet and two extraterrestrial bodies (Vesta and Ceres).',
    sourceLabel: 'NASA Science (Dawn)',
  },
  {
    id: 'insertion-jupiter-juno-2016-07-05',
    kind: 'insertion',
    date: '2016-07-05',
    title: 'Juno — Jupiter Polar Orbit Insertion',
    craftSlug: 'juno',
    bodySlug: 'jupiter',
    owner: 'NASA / JPL',
    summary: '35-minute main engine burn placed Juno into a 53-day polar capture orbit skimming Jupiter’s intense radiation belts.',
    sourceLabel: 'NASA Science (Juno)',
  },
]

// Map notable spacecraft names/slugs to their destination Solar System world
const CRAFT_DESTINATION_RULES: Array<[RegExp, string]> = [
  [/rosetta|philae/i, '67p-churyumov-gerasimenko'],
  [/deep\s*impact/i, '9p-tempel-1'],
  [/dart\b|liciacube/i, 'didymos'],
  [/osiris[-\s]?rex/i, 'bennu'],
  [/hayabusa\s*2/i, 'ryugu'],
  [/hayabusa\b|muses-c/i, 'itokawa'],
  [/near|shoemaker/i, 'eros'],
  [/cassini|huygens/i, 'saturn'],
  [/juno|galileo|europa\s*clipper|juice/i, 'jupiter'],
  [/new\s*horizons/i, 'pluto'],
  [/messenger|bepicolombo|mariner\s*10/i, 'mercury'],
  [/magellan|akatsuki|venus|venera|vega\s*[12]/i, 'venus'],
  [/voyager\s*2/i, 'neptune'],
  [/voyager\s*1/i, 'saturn'],
  [/pioneer\s*11/i, 'saturn'],
  [/pioneer\s*10/i, 'jupiter'],
  [/dawn/i, 'ceres'],
  [/psyche/i, 'psyche'],
  [/lucy/i, 'jupiter'],
  [/parker|solar\s*orbiter|soho|ulysses|stereo/i, 'sun'],
  [/mars|maven|curiosity|perseverance|ingenuity|insight|viking|pathfinder|opportunity|spirit|phoenix|tianwen|hope|exomars|odyssey|mro|reconnaissance|mariner\s*[4679]|phobos|fobos/i, 'mars'],
  [/apollo|luna|lunar|chang'?e|chandrayaan|artemis|lro|grail|ladee|clementine|smart-1|kaguya|selene|slim|odysseus|peregrine|blue\s*ghost|beresheet|hakuto|danuri|ranger|surveyor|zond/i, 'luna'],
]

export function eraForYear(year: number): string {
  if (year >= 2020) return '2020s'
  if (year >= 2010) return '2010s'
  if (year >= 2000) return '2000s'
  if (year >= 1990) return '1990s'
  if (year >= 1980) return '1980s'
  if (year >= 1970) return '1970s'
  if (year >= 1960) return '1960s'
  if (year >= 1950) return '1950s'
  return 'Pre-1950'
}

export function parseDateToSortKey(rawDate: string | null | undefined): {
  date: string
  year: number
  sortKey: number
} | null {
  if (!rawDate) return null
  const trimmed = String(rawDate).trim()
  const m = trimmed.match(/^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?/)
  if (!m) return null
  const year = Number(m[1])
  if (!Number.isFinite(year) || year < 1500 || year > 2100) return null
  const month = m[2] ? Math.min(12, Math.max(1, Number(m[2]))) : 6
  const day = m[3] ? Math.min(31, Math.max(1, Number(m[3]))) : 15
  const date = m[2]
    ? `${m[1]}-${String(month).padStart(2, '0')}${m[3] ? `-${String(day).padStart(2, '0')}` : ''}`
    : m[1]
  return {
    date,
    year,
    sortKey: year * 10000 + month * 100 + day,
  }
}

export function classifyLanderEvent(
  lander: LanderRecord,
  worldSlug: string
): { kind: 'landing' | 'collision'; profile: AnimationProfile } {
  const blob = `${lander.name} ${lander.comment || ''} ${lander.lander_type_label || ''}`.toLowerCase()
  const ltype = (lander.lander_type || '').toUpperCase()

  const isPlunge =
    GAS_GIANTS.has(worldSlug) ||
    /\b(plunge|deorbit|grand finale|entry probe|burn up)\b/.test(blob)
  if (isPlunge) {
    return { kind: 'collision', profile: 'atmo-plunge' }
  }

  const isImpact =
    ltype === 'I' ||
    /\b(impact|impactor|crash|dart\b|kinetic|hard land|lunar impact|descent to 67p|end of mission)\b/.test(
      blob
    )
  if (isImpact) {
    return { kind: 'collision', profile: 'kinetic-impact' }
  }

  if (/\b(bounced|bounce|agilkia|philae)\b/.test(blob) && worldSlug.startsWith('67p')) {
    return { kind: 'landing', profile: 'comet-bounce' }
  }

  if (worldSlug in ATMOSPHERE_COLORS) {
    return { kind: 'landing', profile: 'atmo-entry' }
  }

  return { kind: 'landing', profile: 'vacuum-landing' }
}

/**
 * GCAT `landercat` occasionally emits a separate Component (`lander_type === 'C'`) row
 * for a still-attached sample-return capsule sharing the exact same contact date as its
 * parent spacecraft (e.g. `OSIRIS-REx SRC`, "Sample return capsule, attached to O-REx",
 * on Bennu 2020-10-20). Deduplicate those attached-component rows on the contact body
 * while preserving separate Earth capsule returns (which occur on Earth on a later date).
 */
export function isRedundantAttachedComponent(
  lander: LanderRecord,
  siblingsOnSameBody: LanderRecord[]
): boolean {
  const lt = String(lander.lander_type || '').toUpperCase().trim()
  if (lt !== 'C') return false
  if (!/\battached\s+to\b/i.test(String(lander.comment || ''))) return false
  const dateKey = String(lander.land_date || '').slice(0, 10)
  if (!dateKey) return false
  return siblingsOnSameBody.some(
    (other) =>
      other !== lander &&
      String(other.lander_type || '').toUpperCase().trim() !== 'C' &&
      String(other.land_date || '').slice(0, 10) === dateKey
  )
}

/**
 * Resolve the display target name and site label for lander/impactor events whose
 * actual target is a minor moonlet linked to its primary system page in Compendium
 * (e.g. NASA DART impacted Dimorphos, moonlet of 65803 Didymos).
 */
export function resolveLanderTargetDisplay(
  lander: LanderRecord,
  bodySlug: string,
  bodyName: string
): { targetName: string; site: string | null; commentOverride: string | null } {
  const jcat = String(lander.jcat || '').toUpperCase().trim()
  if (jcat === 'D01089' || (bodySlug === 'didymos' && /\bdart\b/i.test(lander.name))) {
    return {
      targetName: 'Dimorphos',
      site: lander.landing_site || 'Dimorphos (Didymos system)',
      commentOverride: 'Kinetic impact on Dimorphos (moonlet of 65803 Didymos)',
    }
  }
  return {
    targetName: bodyName,
    site: lander.landing_site || null,
    commentOverride: null,
  }
}

export function inferLaunchOrbitRegime(
  rawOrbit: string | null | undefined,
  targetBodySlug: string,
  isDeepSpaceFlag = false
): { regime: LaunchOrbitRegime; label: string } {
  const code = String(rawOrbit || '').toUpperCase().trim()
  if (targetBodySlug === 'luna' || /\b(CLO|TLI|LTO|LUNAR|CISLUNAR|MOON)\b/.test(code)) {
    return { regime: 'lunar', label: 'TLI · Cislunar' }
  }
  if (
    isDeepSpaceFlag ||
    (targetBodySlug !== 'earth' && targetBodySlug !== 'luna') ||
    /\b(DSO|HCO|HELIOCENTRIC|ESCAPE|DEEP SPACE|SEL1|SEL2|L1|L2)\b/.test(code)
  ) {
    return { regime: 'deep-space', label: 'Escape · Deep Space' }
  }
  if (/\b(GEO|GTO|GSO|GEOS|GEOSTATIONARY|GEOSYNCHRONOUS|HEO|EEO|MOLNIYA)\b/.test(code)) {
    return { regime: 'geo', label: code.includes('GTO') ? 'GTO' : 'GEO / High Orbit' }
  }
  if (/\b(MEO|MTO|MEDIUM)\b/.test(code)) {
    return { regime: 'meo', label: 'MEO' }
  }
  if (/\b(SSO|SUN-SYNCHRONOUS)\b/.test(code)) {
    return { regime: 'leo', label: 'SSO · LEO' }
  }
  return { regime: 'leo', label: 'LEO' }
}

function inferCraftTargetSlug(name: string, plName: string | null, primaryBody: string | null): string {
  const text = `${name} ${plName || ''}`
  for (const [re, slug] of CRAFT_DESTINATION_RULES) {
    if (re.test(text)) return slug
  }
  if (primaryBody && primaryBody.toLowerCase() !== 'earth') {
    return primaryBody.toLowerCase().replace(/[^a-z0-9]+/g, '-')
  }
  return 'earth'
}

function formatMetaLine(p: any): string {
  const parts: string[] = []
  if (p.semi_major_axis_au != null) parts.push(`${Number(p.semi_major_axis_au).toFixed(2)} AU`)
  if (p.radius_km != null) parts.push(`R ${Math.round(Number(p.radius_km)).toLocaleString()} KM`)
  parts.push(String(p.category || 'BODY').toUpperCase())
  if (p.lander_count > 0) parts.push(`${p.lander_count} LANDING${p.lander_count === 1 ? '' : 'S'}`)
  if (p.book_count > 0) parts.push(`${p.book_count} SCI-FI BOOK${p.book_count === 1 ? '' : 'S'}`)
  return parts.join(' · ')
}

function slugToken(raw: string): string {
  return raw
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

// Shared singleton state across CosmosView & TimelineView
const loading = ref(false)
const loaded = ref(false)
const error = ref<string | null>(null)
const bodies = shallowRef<CosmicBody[]>([])
const bodyBySlug = shallowRef<Map<string, CosmicBody>>(new Map())
const events = shallowRef<HistoricEvent[]>([])
const eventById = shallowRef<Map<string, HistoricEvent>>(new Map())
const books = shallowRef<CosmicBook[]>([])
const dataUpdatedAt = ref<string | null>(null)

let inflightPromise: Promise<void> | null = null

async function fetchJson<T>(url: string): Promise<T> {
  const resp = await fetch(url)
  if (!resp.ok) throw new Error(`HTTP ${resp.status} for ${url}`)
  return (await resp.json()) as T
}

async function loadAllCosmicData(): Promise<void> {
  if (loaded.value) return
  if (inflightPromise) return inflightPromise

  loading.value = true
  error.value = null

  inflightPromise = (async () => {
    try {
      const [indexJson, homepageJson, planetMeshJson, asteroidMeshJson, craftMeshJson, rocketMeshJson] = await Promise.all([
        fetchJson<any>(`${GCS_WEBSITE_BASE}/catalogues/index.json`),
        fetchJson<any>(`${GCS_WEBSITE_BASE}/homepage.json`).catch(() => ({})),
        fetchJson<any>(`${GCS_MESHES_BASE}/planets/manifest.json`).catch(() => ({ items: [] })),
        fetchJson<any>(`${GCS_MESHES_BASE}/asteroids/manifest.json`).catch(() => ({ items: [] })),
        fetchJson<any>(`${GCS_MESHES_BASE}/spacecraft/manifest.json`).catch(() => ({ items: [] })),
        fetchJson<any>(`${GCS_MESHES_BASE}/rockets/manifest.json`).catch(() => ({ items: [] })),
      ])

      const revision: string = indexJson.revision || ''
      dataUpdatedAt.value = indexJson.data_updated_through || indexJson.generated_at || null

      const [planetsJson, objectsJson] = await Promise.all([
        revision
          ? fetchJson<any>(`${GCS_WEBSITE_BASE}/catalogues/releases/${revision}/planets.json`).catch(
              () => ({ planets: indexJson.planets || [] })
            )
          : Promise.resolve({ planets: indexJson.planets || [] }),
        revision
          ? fetchJson<any>(`${GCS_WEBSITE_BASE}/catalogues/releases/${revision}/objects.json`).catch(
              () => ({ objects: indexJson.objects || [] })
            )
          : Promise.resolve({ objects: indexJson.objects || [] }),
      ])

      // Build plate lookup maps
      const planetPlates = new Map<string, { url: string; hasRings: boolean; isStar: boolean }>()
      const planetBase = String(planetMeshJson.base_url || `${GCS_MESHES_BASE}/planets`).replace(/\/$/, '')
      for (const item of planetMeshJson.items || []) {
        if (item.slug && item.plate) {
          planetPlates.set(String(item.slug), {
            url: `${planetBase}/${item.plate}`,
            hasRings: Boolean(item.has_rings),
            isStar: Boolean(item.is_star),
          })
        }
      }

      const asteroidPlates = new Map<number, string>()
      const asteroidBase = String(asteroidMeshJson.base_url || `${GCS_MESHES_BASE}/asteroids`).replace(/\/$/, '')
      for (const item of asteroidMeshJson.items || []) {
        if (item.spkid != null && item.plate) {
          asteroidPlates.set(Number(item.spkid), `${asteroidBase}/${item.plate}`)
        }
      }

      const craftPlates = new Map<string, string>()
      const craftBase = String(craftMeshJson.base_url || `${GCS_MESHES_BASE}/spacecraft`).replace(/\/$/, '')
      for (const item of craftMeshJson.items || []) {
        if (item.slug && item.plate) {
          craftPlates.set(String(item.slug), `${craftBase}/${item.plate}`)
        }
      }

      const rocketPlatesBySlug = new Map<string, string>()
      const rocketPlatesByName = new Map<string, string>()
      const rocketBase = String(rocketMeshJson.base_url || `${GCS_MESHES_BASE}/rockets`).replace(/\/$/, '')
      for (const item of rocketMeshJson.items || []) {
        if (!item.plate) continue
        const fullUrl = `${rocketBase}/${item.plate}`
        if (item.slug) rocketPlatesBySlug.set(String(item.slug), fullUrl)
        if (item.name) rocketPlatesByName.set(String(item.name).trim().toLowerCase(), fullUrl)
      }
      const resolveRocketPlate = (vehicleSlug: string | null | undefined, vehicleName: string | null | undefined): string | null => {
        if (vehicleSlug) {
          const exact = rocketPlatesBySlug.get(vehicleSlug)
          if (exact) return exact
          // Strip trailing numeric disambiguator (e.g. 'ariane-5eca-2' -> 'ariane-5eca')
          const stripped = vehicleSlug.replace(/-\d+$/, '')
          const byStripped = rocketPlatesBySlug.get(stripped)
          if (byStripped) return byStripped
        }
        if (vehicleName) {
          const byName = rocketPlatesByName.get(vehicleName.trim().toLowerCase())
          if (byName) return byName
          const byToken = rocketPlatesBySlug.get(slugToken(vehicleName))
          if (byToken) return byToken
        }
        return null
      }

      // Parse books from index.json
      const parsedBooks: CosmicBook[] = (indexJson.books || []).map((b: any) => ({
        slug: String(b.slug),
        title: String(b.title),
        author: String(b.author || 'Unknown'),
        pubYear: b.pub_year != null ? Number(b.pub_year) : null,
        firstPubYear: b.first_pub_year != null ? Number(b.first_pub_year) : null,
        editionYear: b.edition_year != null ? Number(b.edition_year) : null,
        totalMentions: b.total_body_mentions != null ? Number(b.total_body_mentions) : null,
        primaryBodySlug: b.primary_body_slug || null,
        primaryBodyName: b.primary_body_name || null,
        source: String(b.source || 'HathiTrust EF v2.5'),
        hathitrustUrl: b.hathitrust_url || null,
        bodies: Array.isArray(b.bodies) ? b.bodies : [],
      }))

      const booksByBodySlug = new Map<string, CosmicBook[]>()
      for (const book of parsedBooks) {
        for (const refBody of book.bodies) {
          if (!refBody.slug) continue
          const arr = booksByBodySlug.get(refBody.slug) || []
          arr.push(book)
          booksByBodySlug.set(refBody.slug, arr)
        }
      }

      // Build CosmicBody entries for all 759 Solar System worlds
      const allBodies: CosmicBody[] = []
      const mapBySlug = new Map<string, CosmicBody>()

      const rawPlanets: any[] = planetsJson.planets || indexJson.planets || []
      for (const p of rawPlanets) {
        const slug = String(p.slug)
        const pMesh = planetPlates.get(slug)
        const aPlate = p.jpl_spk_id != null ? asteroidPlates.get(Number(p.jpl_spk_id)) : null
        const plateUrl = pMesh?.url || aPlate || null
        const bodyBooks = booksByBodySlug.get(slug) || []

        const body: CosmicBody = {
          slug,
          kind: 'world',
          name: String(p.name || slug),
          altName: p.alt_name || null,
          category: String(p.category || 'Small Body'),
          worldType: String(p.world_type || '-'),
          primaryBody: p.primary_body || null,
          primarySlug: p.primary_slug || null,
          radiusKm: p.radius_km != null ? Number(p.radius_km) : null,
          massKg: p.mass_kg != null ? Number(p.mass_kg) : null,
          semiMajorAxisAu: p.semi_major_axis_au != null ? Number(p.semi_major_axis_au) : null,
          semiMajorAxisKm: p.semi_major_axis_km != null ? Number(p.semi_major_axis_km) : null,
          eccentricity: p.eccentricity != null ? Number(p.eccentricity) : null,
          inclinationDeg: p.inclination_deg != null ? Number(p.inclination_deg) : null,
          orbPeriodDays: p.orb_period_days != null ? Number(p.orb_period_days) : null,
          rotPeriodDays: p.rot_period_days != null ? Number(p.rot_period_days) : null,
          spkid: p.jpl_spk_id != null ? Number(p.jpl_spk_id) : null,
          hasRings: pMesh?.hasRings || slug === 'saturn' || slug === 'uranus',
          isStar: pMesh?.isStar || slug === 'sun',
          inGcat: Boolean(p.in_gcat),
          inDamit: Boolean(p.in_damit),
          plateUrl,
          landerCount: Number(p.lander_count || 0),
          deepSpaceCount: Number(p.deep_space_count || 0),
          bookCount: Number(p.book_count || bodyBooks.length),
          moons: Array.isArray(p.moons) ? p.moons : [],
          landers: Array.isArray(p.landers) ? p.landers : [],
          books: bodyBooks,
          metaLine: formatMetaLine(p),
          compendiumPath: `/planets/${slug}.html`,
        }
        allBodies.push(body)
        mapBySlug.set(slug, body)
      }

      // Build CosmicBody entries for landmark spacecraft from objects.json
      const rawObjects: any[] = objectsJson.objects || indexJson.objects || []
      for (const o of rawObjects) {
        const slug = String(o.slug)
        const craftSlug = mapBySlug.has(slug) ? `craft-${slug}` : slug
        const targetSlug = inferCraftTargetSlug(String(o.name || ''), o.pl_name || null, o.primary_body || null)
        const targetWorld = mapBySlug.get(targetSlug)
        const cPlate = craftPlates.get(slug) || null

        const parts = [
          o.launch_date ? `LAUNCH ${String(o.launch_date).slice(0, 10)}` : null,
          o.orbit_regime_label || o.status_label || 'SPACECRAFT',
          o.owner_name || o.state || null,
        ].filter(Boolean)

        const craftBody: CosmicBody = {
          slug: craftSlug,
          kind: 'spacecraft',
          name: String(o.pl_name || o.name || slug),
          altName: o.name && o.pl_name && o.name !== o.pl_name ? String(o.name) : null,
          category: 'Spacecraft',
          worldType: 'SC',
          primaryBody: targetWorld?.name || o.primary_body || 'Earth',
          primarySlug: targetWorld?.slug || 'earth',
          radiusKm: null,
          massKg: o.mass_kg != null ? Number(o.mass_kg) : null,
          semiMajorAxisAu: targetWorld?.semiMajorAxisAu ?? 1.0,
          semiMajorAxisKm: null,
          eccentricity: null,
          inclinationDeg: o.inclination_deg != null ? Number(o.inclination_deg) : null,
          orbPeriodDays: null,
          rotPeriodDays: null,
          spkid: null,
          hasRings: false,
          isStar: false,
          inGcat: true,
          inDamit: false,
          plateUrl: cPlate,
          landerCount: 0,
          deepSpaceCount: 0,
          bookCount: 0,
          moons: [],
          landers: [],
          books: [],
          metaLine: parts.join(' · ').toUpperCase(),
          compendiumPath: `/objects/${slug}.html`,
          launchDate: o.launch_date || null,
          vehicleName: o.vehicle_name || null,
          siteName: o.site_name || null,
          ownerName: o.owner_name || o.owner_code || null,
          orbitRegimeLabel: o.orbit_regime_label || o.status_label || null,
        }
        allBodies.push(craftBody)
        mapBySlug.set(craftSlug, craftBody)
      }

      // Synthesize unified HistoricEvent stream
      const allEvents: HistoricEvent[] = []
      const seenEventIds = new Set<string>()
      const makeUniqueId = (base: string): string => {
        let cand = slugToken(base) || 'event'
        let n = 2
        while (seenEventIds.has(cand)) {
          cand = `${slugToken(base)}-${n}`
          n++
        }
        seenEventIds.add(cand)
        return cand
      }

      // 1. Landings, Touchdowns & Collisions/Impacts from all visited worlds (469 Landercat events)
      for (const body of allBodies) {
        if (body.kind !== 'world' || !body.landers.length) continue
        for (const lander of body.landers) {
          if (isRedundantAttachedComponent(lander, body.landers)) continue
          const parsed = parseDateToSortKey(lander.land_date || lander.launch_date)
          if (!parsed) continue
          const { kind, profile } = classifyLanderEvent(lander, body.slug)
          const { targetName, site, commentOverride } = resolveLanderTargetDisplay(
            lander,
            body.slug,
            body.name
          )
          const id = makeUniqueId(`${kind}-${body.slug}-${lander.name}-${parsed.date}`)
          const actionVerb =
            profile === 'atmo-plunge'
              ? 'Atmospheric plunge into'
              : kind === 'collision'
                ? 'Impact on'
                : profile === 'comet-bounce'
                  ? 'Touchdown & bounce on'
                  : 'Touchdown on'

          const summaryParts = [
            commentOverride || lander.comment || `${actionVerb} ${targetName}`,
            site ? `Site: ${site}` : null,
            lander.duration_days != null && lander.duration_days > 0
              ? `Surface ops: ${Math.round(lander.duration_days).toLocaleString()} days`
              : null,
          ].filter(Boolean)

          const craftMatchKey = slugToken(lander.name)
          const craftPlate =
            craftPlates.get(craftMatchKey) ||
            (craftMatchKey.includes('philae') || craftMatchKey.includes('rosetta')
              ? craftPlates.get('rosetta') || null
              : null)

          allEvents.push({
            id,
            kind,
            date: parsed.date,
            year: parsed.year,
            sortKey: parsed.sortKey,
            era: eraForYear(parsed.year),
            title: `${lander.name} — ${actionVerb} ${targetName}`,
            subtitle: `${lander.owner_name || lander.state || 'Spaceflight'} · ${lander.lander_type_label}`,
            summary: summaryParts.join(' · '),
            bodySlug: body.slug,
            bodyName: body.name,
            bodyCategory: body.category,
            bodyPlateUrl: body.plateUrl,
            craftPlateUrl: craftPlate,
            hasRings: body.hasRings,
            atmosphereColor: ATMOSPHERE_COLORS[body.slug] || null,
            owner: lander.owner_name || lander.owner_code || lander.state || null,
            site,
            vehicle: null,
            animationProfile: profile,
            hasAnimation: true,
            featured: true,
            compendiumPath: body.compendiumPath,
          })
        }
      }

      // 2. Landmark Launches from objects.json (300 spacecraft) — all launches get live ascent insets
      //    with their matched rocket plate when available, while keeping target worlds linked cleanly.
      const seenLaunchTags = new Set<string>()
      const individualLaunchesByYear = new Map<number, number>()
      const earthWorld = mapBySlug.get('earth')

      for (const o of rawObjects) {
        const parsed = parseDateToSortKey(o.launch_date)
        if (!parsed) continue
        if (o.launch_tag) seenLaunchTags.add(String(o.launch_tag))
        individualLaunchesByYear.set(parsed.year, (individualLaunchesByYear.get(parsed.year) || 0) + 1)

        const slug = String(o.slug)
        const craftName = String(o.pl_name || o.name || slug)
        const targetSlug = inferCraftTargetSlug(String(o.name || ''), o.pl_name || null, o.primary_body || null)
        const targetWorld = mapBySlug.get(targetSlug) || earthWorld
        const cPlate = craftPlates.get(slug) || null
        const rPlate = resolveRocketPlate(o.vehicle_slug, o.vehicle_name)
        const isDeepSpaceTarget = targetSlug !== 'earth' && targetWorld != null

        const launchId = makeUniqueId(`launch-${slug}-${parsed.date}`)
        const launchSummary = [
          o.vehicle_name ? `Launched aboard ${o.vehicle_name}` : 'Orbital launch',
          o.site_name ? `from ${o.site_name}` : null,
          isDeepSpaceTarget ? `bound for ${targetWorld!.name}` : null,
          o.orbit_regime_label ? `(${o.orbit_regime_label})` : null,
        ]
          .filter(Boolean)
          .join(' ')

        const orbitInfo = inferLaunchOrbitRegime(
          o.orbit_regime || o.op_orbit || o.orbit_regime_label,
          isDeepSpaceTarget ? targetWorld!.slug : 'earth',
          o.status === 'DSO'
        )

        allEvents.push({
          id: launchId,
          kind: 'launch',
          date: parsed.date,
          year: parsed.year,
          sortKey: parsed.sortKey,
          era: eraForYear(parsed.year),
          title: `${craftName} Launch`,
          subtitle: `${o.owner_name || o.state || 'Spaceflight'}${o.vehicle_name ? ` · ${o.vehicle_name}` : ''}`,
          summary: launchSummary,
          bodySlug: isDeepSpaceTarget ? targetWorld!.slug : 'earth',
          bodyName: isDeepSpaceTarget ? targetWorld!.name : 'Earth',
          bodyCategory: isDeepSpaceTarget ? targetWorld!.category : 'Planet',
          bodyPlateUrl: earthWorld?.plateUrl || null,
          craftPlateUrl: cPlate,
          rocketPlateUrl: rPlate,
          hasRings: false,
          atmosphereColor: ATMOSPHERE_COLORS.earth,
          owner: o.owner_name || o.state || null,
          site: o.site_name || null,
          vehicle: o.vehicle_name || null,
          orbitRegime: orbitInfo.regime,
          orbitLabel: o.orbit_regime_label || orbitInfo.label,
          sourceLabel: 'GCAT Launch Catalog',
          animationProfile: 'orbital-launch',
          hasAnimation: true,
          featured: Boolean(o.is_landmark || rPlate || cPlate || isDeepSpaceTarget),
          compendiumPath: `/objects/${slug}.html`,
        })
      }

      // 2a. Latest 30 orbital launches from homepage.json (auto-refreshed daily from launch.parquet)
      const recentLaunches: any[] = Array.isArray(homepageJson?.recent_launches)
        ? homepageJson.recent_launches
        : []
      let oldestRecentSortKey = Number.MAX_SAFE_INTEGER
      let latestRecentYear = 0
      for (const rl of recentLaunches) {
        const tag = rl.launch_tag ? String(rl.launch_tag) : ''
        const parsed = parseDateToSortKey(rl.date)
        if (!parsed) continue
        if (parsed.year > latestRecentYear) latestRecentYear = parsed.year
        if (parsed.sortKey < oldestRecentSortKey) oldestRecentSortKey = parsed.sortKey
        if (tag && seenLaunchTags.has(tag)) continue
        if (tag) seenLaunchTags.add(tag)
        individualLaunchesByYear.set(parsed.year, (individualLaunchesByYear.get(parsed.year) || 0) + 1)

        const missionName = String(rl.mission || rl.flight || tag || 'Orbital Launch')
        const rPlate = resolveRocketPlate(rl.vehicle_slug, rl.vehicle_name)
        const outcomeNote = rl.success === false ? 'Launch anomaly / failure' : 'Orbital launch'
        const summary = [
          rl.vehicle_name ? `${outcomeNote} aboard ${rl.vehicle_name}` : outcomeNote,
          rl.site_name ? `from ${rl.site_name}` : null,
          rl.dest && rl.dest !== '-' ? `→ ${rl.dest}` : null,
        ]
          .filter(Boolean)
          .join(' ')

        const recentTargetSlug = inferCraftTargetSlug(missionName, rl.dest || null, null)
        const recentOrbit = inferLaunchOrbitRegime(
          rl.dest,
          recentTargetSlug,
          Boolean(rl.is_deep_space)
        )

        allEvents.push({
          id: makeUniqueId(`recent-launch-${tag || missionName}-${parsed.date}`),
          kind: 'launch',
          date: parsed.date,
          year: parsed.year,
          sortKey: parsed.sortKey,
          era: eraForYear(parsed.year),
          title: `${missionName} Launch`,
          subtitle: `${rl.org_name || rl.org_code || 'Orbital'}${rl.vehicle_name ? ` · ${rl.vehicle_name}` : ''}`,
          summary,
          bodySlug: recentTargetSlug !== 'earth' && mapBySlug.has(recentTargetSlug) ? recentTargetSlug : 'earth',
          bodyName: recentTargetSlug !== 'earth' && mapBySlug.has(recentTargetSlug) ? mapBySlug.get(recentTargetSlug)!.name : 'Earth',
          bodyCategory: recentTargetSlug !== 'earth' && mapBySlug.has(recentTargetSlug) ? mapBySlug.get(recentTargetSlug)!.category : 'Planet',
          bodyPlateUrl: earthWorld?.plateUrl || null,
          craftPlateUrl: null,
          rocketPlateUrl: rPlate,
          hasRings: false,
          atmosphereColor: ATMOSPHERE_COLORS.earth,
          owner: rl.org_name || rl.org_code || null,
          site: rl.site_name || null,
          vehicle: rl.vehicle_name || null,
          orbitRegime: recentOrbit.regime,
          orbitLabel: recentOrbit.label,
          sourceLabel: 'GCAT Daily Launch Log',
          animationProfile: 'orbital-launch',
          hasAnimation: true,
          featured: true,
          compendiumPath: rl.vehicle_slug ? `/rockets/${rl.vehicle_slug}.html` : '/rockets/',
        })
      }

      // 2b. Yearly orbital launch roll-up summary cards for historic non-featured launches (1957–present)
      const launchesByYear: any[] = Array.isArray(homepageJson?.launches_by_year)
        ? homepageJson.launches_by_year
        : []
      for (const row of launchesByYear) {
        const yr = Number(row.year)
        const orbital = Number(row.orbital || 0)
        if (!Number.isFinite(yr) || orbital <= 0) continue
        const successes = Number(row.successes || 0)
        const deepSpace = Number(row.deep_space || 0)
        const payloadTons = Number(row.payload_t || 0)
        const successRate = orbital > 0 ? Math.round((successes / orbital) * 1000) / 10 : 0
        const featuredCount = individualLaunchesByYear.get(yr) || 0
        const otherFlights = Math.max(0, orbital - featuredCount)
        const topOrgs: Array<{ name: string; count: number }> = Array.isArray(row.top_orgs) ? row.top_orgs : []
        const topVehicles: Array<{ name: string; slug: string | null; count: number }> = Array.isArray(
          row.top_vehicles
        )
          ? row.top_vehicles
          : []

        // Keep latest individual recent launches at the very top of the current year,
        // placing that year's YTD roll-up right beneath them; past years lead with their annual rollup.
        const rollupSortKey =
          yr === latestRecentYear && oldestRecentSortKey < Number.MAX_SAFE_INTEGER
            ? oldestRecentSortKey - 1
            : yr * 10000 + 1231

        const topOrgText = topOrgs.length
          ? `Top operators: ${topOrgs.map((o) => `${o.name} (${o.count})`).join(', ')}`
          : null
        const summaryParts = [
          `${orbital.toLocaleString()} orbital launches (${successRate}% success)`,
          deepSpace > 0 ? `${deepSpace} deep-space` : null,
          payloadTons > 0 ? `${Math.round(payloadTons).toLocaleString()} t to orbit` : null,
          topOrgText,
        ].filter(Boolean)

        allEvents.push({
          id: makeUniqueId(`rollup-${yr}-orbital-launches`),
          kind: 'rollup',
          date: yr === latestRecentYear ? `${yr} YTD` : String(yr),
          year: yr,
          sortKey: rollupSortKey,
          era: eraForYear(yr),
          title: `${yr} Orbital Launch Roll-Up`,
          subtitle:
            otherFlights > 0
              ? `Summarizing ${otherFlights.toLocaleString()} additional orbital flights (${orbital.toLocaleString()} total in ${yr})`
              : `${orbital.toLocaleString()} orbital launches in ${yr}`,
          summary: summaryParts.join(' · '),
          bodySlug: 'earth',
          bodyName: 'Earth',
          bodyCategory: 'Planet',
          bodyPlateUrl: earthWorld?.plateUrl || null,
          craftPlateUrl: null,
          rocketPlateUrl: null,
          hasRings: false,
          atmosphereColor: ATMOSPHERE_COLORS.earth,
          owner: topOrgs[0]?.name || null,
          site: null,
          vehicle: topVehicles[0]?.name || null,
          sourceLabel: 'GCAT Annual Summary',
          animationProfile: 'orbital-launch',
          hasAnimation: false,
          featured: false,
          compendiumPath: '/rockets/',
          rollupStats: {
            orbital,
            successes,
            successRate,
            deepSpace,
            payloadTons,
            featuredCount,
            otherFlights,
            topOrgs,
            topVehicles,
          },
        })
      }

      // 2b. Sourced deep-space flybys & orbital insertions (verified encounter dates & types)
      for (const enc of SOURCED_DEEP_SPACE_ENCOUNTERS) {
        const parsed = parseDateToSortKey(enc.date)
        if (!parsed) continue
        const targetWorld = mapBySlug.get(enc.bodySlug)
        if (!targetWorld) continue
        const id = makeUniqueId(enc.id)
        allEvents.push({
          id,
          kind: enc.kind,
          date: parsed.date,
          year: parsed.year,
          sortKey: parsed.sortKey,
          era: eraForYear(parsed.year),
          title: enc.title,
          subtitle: `${enc.owner} · ${enc.kind === 'flyby' ? 'Planetary Flyby' : 'Orbital Insertion'}`,
          summary: enc.summary,
          bodySlug: targetWorld.slug,
          bodyName: targetWorld.name,
          bodyCategory: targetWorld.category,
          bodyPlateUrl: targetWorld.plateUrl,
          craftPlateUrl: craftPlates.get(enc.craftSlug) || null,
          rocketPlateUrl: null,
          hasRings: targetWorld.hasRings,
          atmosphereColor: ATMOSPHERE_COLORS[targetWorld.slug] || null,
          owner: enc.owner,
          site: null,
          vehicle: null,
          sourceLabel: enc.sourceLabel,
          animationProfile: enc.kind === 'flyby' ? 'flyby-pass' : 'orbit-capture',
          hasAnimation: true,
          featured: true,
          compendiumPath: targetWorld.compendiumPath,
        })
      }

      // 3. Sci-Fi Book Publishing Milestones (521 novels from HathiTrust EF v2.5 + Modern SF)
      for (const book of parsedBooks) {
        if (book.pubYear == null) continue
        const targetSlug = book.primaryBodySlug || book.bodies[0]?.slug || 'mars'
        const targetWorld = mapBySlug.get(targetSlug) || mapBySlug.get('mars')
        const id = makeUniqueId(`book-${book.slug}-${book.pubYear}`)
        const bodyNames = book.bodies
          .slice(0, 4)
          .map((b) => b.name)
          .join(', ')
        const mentionNote =
          book.totalMentions != null
            ? `${book.totalMentions.toLocaleString()} measured Solar System references (${book.source})`
            : `Modern SF landmark (${book.source})`

        allEvents.push({
          id,
          kind: 'book',
          date: String(book.pubYear),
          year: book.pubYear,
          sortKey: book.pubYear * 10000 + 615,
          era: eraForYear(book.pubYear),
          title: book.title,
          subtitle: `${book.author} · Published ${book.pubYear}`,
          summary: `${mentionNote}${bodyNames ? ` · Worlds: ${bodyNames}` : ''}`,
          bodySlug: targetWorld?.slug || targetSlug,
          bodyName: targetWorld?.name || book.primaryBodyName || 'Solar System',
          bodyCategory: targetWorld?.category || 'Planet',
          bodyPlateUrl: targetWorld?.plateUrl || null,
          craftPlateUrl: null,
          hasRings: Boolean(targetWorld?.hasRings),
          atmosphereColor: targetWorld ? ATMOSPHERE_COLORS[targetWorld.slug] || null : null,
          owner: book.author,
          site: null,
          vehicle: null,
          animationProfile: 'orbit-capture',
          hasAnimation: false,
          featured: (book.totalMentions ?? 0) >= 80,
          compendiumPath: `/books/${book.slug}.html`,
          hathitrustUrl: book.hathitrustUrl,
          mentionCount: book.totalMentions,
          author: book.author,
          relatedBodies: book.bodies.slice(0, 6).map((b) => ({
            slug: b.slug,
            name: b.name,
            mentionCount: b.mention_count,
            relationship: b.relationship,
          })),
        })
      }

      // Sort reverse-chronological by default (newest first)
      allEvents.sort((a, b) => b.sortKey - a.sortKey || a.title.localeCompare(b.title))

      const evMap = new Map<string, HistoricEvent>()
      for (const ev of allEvents) evMap.set(ev.id, ev)

      bodies.value = allBodies
      bodyBySlug.value = mapBySlug
      books.value = parsedBooks
      events.value = allEvents
      eventById.value = evMap
      loaded.value = true
    } catch (e: any) {
      error.value = e?.message || 'Failed to load cosmic catalog data'
      inflightPromise = null
    } finally {
      loading.value = false
    }
  })()

  return inflightPromise
}

export function useCosmicData() {
  return {
    loading,
    loaded,
    error,
    bodies,
    bodyBySlug,
    events,
    eventById,
    books,
    dataUpdatedAt,
    loadAllCosmicData,
  }
}
