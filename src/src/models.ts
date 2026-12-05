// Import consumer-facing .preql model files at build time as raw strings.
// Low-level per-source ingests that are unified into a higher-level consumer
// model (such as `celestial_bodies.preql`, which merges GCAT Worlds, NASA JPL
// SBDB, and DAMIT 3D asteroid shapes) are intentionally excluded so the chat
// always queries the cleanest, ingest-decoupled semantic layer.
const RAW_INGEST_EXCLUDES = new Set([
  'worlds.preql',
  'small_bodies.preql',
  'damit.preql',
])

const preqlModules = import.meta.glob('../../data/raw/*.preql', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

export interface PreqlModel {
  id: string
  name: string
  contents: string
  type: 'preql'
}

export const PREQL_MODELS: PreqlModel[] = Object.entries(preqlModules)
  .filter(([path]) => !RAW_INGEST_EXCLUDES.has(path.split('/').pop()!))
  .map(([path, contents]) => {
    const filename = path.split('/').pop()!
    return {
      id: filename,
      name: filename.replace('.preql', ''),
      contents,
      type: 'preql' as const,
    }
  })
