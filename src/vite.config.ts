import { defineConfig, type Plugin, type ResolvedConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { nodePolyfills } from 'vite-plugin-node-polyfills'
import fs from 'fs'
import path from 'path'

const SPA_STATIC_ROUTES = ['timeline', 'rockets', 'satellites', 'engines', 'chat', 'info']

function normalizeBase(raw?: string): string {
  if (!raw) return '/space_reporting/'
  const trimmed = raw.trim()
  if (trimmed === '' || trimmed === '/') return '/'
  return `/${trimmed.replace(/^\/+|\/+$/g, '')}/`
}

/**
 * Emit static route entrypoints (`satellites/index.html`, etc.) and update
 * `404.html` with the resolved Vite base path so the SPA works cleanly on
 * static hosts without server-side rewrite rules (such as Porkbun under
 * `compendium.space/explorer/`) as well as GitHub Pages.
 */
function spaStaticRoutesPlugin(): Plugin {
  let resolved: ResolvedConfig
  return {
    name: 'spa-static-routes',
    configResolved(config) {
      resolved = config
    },
    closeBundle() {
      const outDir = path.resolve(resolved.root, resolved.build.outDir)
      const indexPath = path.join(outDir, 'index.html')
      if (!fs.existsSync(indexPath)) return

      const indexHtml = fs.readFileSync(indexPath, 'utf-8')
      for (const route of SPA_STATIC_ROUTES) {
        const routeDir = path.join(outDir, route)
        fs.mkdirSync(routeDir, { recursive: true })
        fs.writeFileSync(path.join(routeDir, 'index.html'), indexHtml, 'utf-8')
      }

      const fallbackPath = path.join(outDir, '404.html')
      if (fs.existsSync(fallbackPath)) {
        const fallbackHtml = fs.readFileSync(fallbackPath, 'utf-8')
        const updated = fallbackHtml.replace(
          /location\.replace\(['"][^'"]*['"]\)/,
          `location.replace(${JSON.stringify(resolved.base)})`
        )
        fs.writeFileSync(fallbackPath, updated, 'utf-8')
      }
    },
  }
}

export default defineConfig({
  plugins: [
    vue(),
    // Polyfill Node crypto and stream for trilogy-studio-components
    nodePolyfills({
      include: ['crypto', 'stream'],
      globals: {
        Buffer: true,
        global: true,
        process: true,
      },
      protocolImports: true,
    }),
    spaStaticRoutesPlugin(),
  ],
  base: normalizeBase(process.env.VITE_BASE_PATH),
  resolve: {
    alias: {
      // Stub out @motherduck/wasm-client since it's dynamically imported by trilogy-studio-components
      // but not actually used in this project
      '@motherduck/wasm-client': path.resolve(__dirname, 'src/stubs/motherduck-stub.js'),
    },
  },
  optimizeDeps: {
    exclude: ['@motherduck/wasm-client'],
  },
  build: {
    rollupOptions: {
      external: ['@motherduck/wasm-client'],
    },
  },
})
