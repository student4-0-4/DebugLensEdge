import { readFileSync } from 'node:fs'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

interface PackageManifest {
  readonly version: string
}

const manifest = JSON.parse(
  readFileSync(new URL('./package.json', import.meta.url), 'utf8'),
) as PackageManifest

/**
 * `vite preview` serves the production build, which calls the API on its own
 * origin (`/api/...`). The preview server forwards those requests to a locally
 * running API, emulating a same-origin production deployment.
 */
const PREVIEW_API_TARGET = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // One .env file at the repository root configures the whole stack. Vite only
  // exposes VITE_-prefixed variables to browser code.
  envDir: '../..',
  define: {
    __DASHBOARD_VERSION__: JSON.stringify(manifest.version),
  },
  server: {
    host: 'localhost',
    port: 5173,
    // Fail loudly instead of silently moving to a port the API's CORS
    // allowlist does not know about.
    strictPort: true,
  },
  preview: {
    host: 'localhost',
    port: 4173,
    strictPort: true,
    proxy: {
      '/api': { target: PREVIEW_API_TARGET },
    },
  },
  test: {
    // e2e/ holds the Playwright tests (pnpm test:e2e).
    include: ['src/**/*.test.{ts,tsx}'],
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
    unstubGlobals: true,
    unstubEnvs: true,
    // pnpm test:coverage; the HTML report lands in coverage/ (ignored by Git).
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/test/**', 'src/main.tsx', 'src/env.d.ts'],
      reporter: ['text-summary', 'html'],
    },
  },
})
