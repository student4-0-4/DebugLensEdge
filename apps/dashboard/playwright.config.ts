/**
 * End-to-end tests of the dashboard against the real API (`pnpm test:e2e`).
 * See e2e/stack.ts for the stack and docs/development.md for how to run them.
 *
 * Locally, the tests use the installed Microsoft Edge (no browser download);
 * CI sets DEBUGLENS_E2E_BROWSER=chromium and installs Playwright's Chromium.
 */
import { defineConfig, devices } from '@playwright/test'

import {
  API_URL,
  apiEnvironment,
  DASHBOARD_DIRECTORY,
  DASHBOARD_PORT,
  DASHBOARD_URL,
  E2E_DIRECTORY,
  OUTPUT_DIRECTORY,
  scrubEnvironment,
  uvCommand,
} from './e2e/stack'

scrubEnvironment()

const browser = process.env.DEBUGLENS_E2E_BROWSER ?? 'msedge'
if (browser !== 'msedge' && browser !== 'chromium') {
  throw new Error('DEBUGLENS_E2E_BROWSER must be msedge or chromium')
}
const inCi = process.env.CI !== undefined && process.env.CI !== ''

export default defineConfig({
  testDir: './e2e',
  outputDir: OUTPUT_DIRECTORY,
  // One API and one database serve every test: run them one after another.
  workers: 1,
  fullyParallel: false,
  forbidOnly: inCi,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: inCi
    ? [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]]
    : [['list']],
  use: {
    ...(browser === 'msedge'
      ? { ...devices['Desktop Edge'], channel: 'msedge' }
      : devices['Desktop Chrome']),
    baseURL: DASHBOARD_URL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    // Order matters: a fresh installation first, then the incident story.
    { name: 'fresh', testMatch: 'fresh.spec.ts' },
    { name: 'seed', testMatch: 'seed.setup.ts', dependencies: ['fresh'] },
    {
      name: 'workflow',
      testMatch: /(incident|roles|session|layout)\.spec\.ts$/,
      dependencies: ['seed'],
    },
  ],
  webServer: [
    {
      name: 'API',
      command: uvCommand('debuglens-api'),
      cwd: E2E_DIRECTORY,
      env: apiEnvironment(),
      url: `${API_URL}/api/v1/health/ready`,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      name: 'dashboard',
      command: `pnpm exec vite --port ${String(DASHBOARD_PORT)} --strictPort`,
      cwd: DASHBOARD_DIRECTORY,
      env: { VITE_DEBUGLENS_API_BASE_URL: API_URL },
      url: DASHBOARD_URL,
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
})
