/**
 * The stack that the end-to-end tests run against: the real API, with SQLite
 * in a data directory inside Playwright's output directory (emptied at the
 * start of every run), and the dashboard's Vite dev server. Both use ports of
 * their own, so a development setup on 8000 and 5173 keeps running.
 *
 * Devices and operators are managed on the API host only, so the tests
 * register them with the `debuglens-api` command, as an administrator would.
 * Tokens stay in memory: they are never printed, logged, or written to files.
 */
import { execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const E2E_DIRECTORY = dirname(fileURLToPath(import.meta.url))
export const DASHBOARD_DIRECTORY = resolve(E2E_DIRECTORY, '..')
export const REPOSITORY_ROOT = resolve(DASHBOARD_DIRECTORY, '..', '..')
export const OUTPUT_DIRECTORY = join(DASHBOARD_DIRECTORY, 'test-results')
/** The API's data directory: inside the output directory, so every run starts empty. */
export const DATA_DIRECTORY = join(OUTPUT_DIRECTORY, 'stack')

function port(variable: string, fallback: number): number {
  const value = process.env[variable]
  if (value === undefined || value === '') {
    return fallback
  }
  const parsed = Number(value)
  if (!Number.isInteger(parsed) || parsed < 1024 || parsed > 65535) {
    throw new Error(`${variable} must be a port number from 1024 to 65535`)
  }
  return parsed
}

export const API_PORT = port('DEBUGLENS_E2E_API_PORT', 8787)
export const DASHBOARD_PORT = port('DEBUGLENS_E2E_DASHBOARD_PORT', 5187)
export const API_URL = `http://127.0.0.1:${API_PORT}`
export const DASHBOARD_URL = `http://localhost:${DASHBOARD_PORT}`

/**
 * Drop the DebugLens and Vite settings of the shell that started the tests, so
 * that neither server nor command reads the operator's own configuration (an
 * AI provider, a PostgreSQL URL, another API). Settings of the tests
 * themselves (`DEBUGLENS_E2E_*`) stay.
 */
export function scrubEnvironment(): void {
  for (const key of Object.keys(process.env)) {
    const own = key.startsWith('DEBUGLENS_') && !key.startsWith('DEBUGLENS_E2E_')
    if (own || key.startsWith('VITE_')) {
      Reflect.deleteProperty(process.env, key)
    }
  }
}

/**
 * The API's settings. The servers and commands run in this directory, which
 * holds no `.env` file, so the repository's `.env` is not read either.
 */
export function apiEnvironment(): Record<string, string> {
  return {
    DEBUGLENS_API_DATA_DIR: DATA_DIRECTORY,
    DEBUGLENS_API_HOST: '127.0.0.1',
    DEBUGLENS_API_PORT: String(API_PORT),
    DEBUGLENS_API_CORS_ALLOWED_ORIGINS: DASHBOARD_URL,
    DEBUGLENS_API_RULES_DIR: join(REPOSITORY_ROOT, 'examples', 'rules'),
  }
}

/** The command that starts a workspace program, for `webServer.command`. */
export function uvCommand(program: string): string {
  return `uv run --project "${REPOSITORY_ROOT}" --no-sync ${program}`
}

function uvRun(
  program: string,
  args: readonly string[],
  environment: Readonly<Record<string, string>> = {},
): string {
  try {
    return execFileSync(
      'uv',
      ['run', '--project', REPOSITORY_ROOT, '--no-sync', program, ...args],
      {
        cwd: E2E_DIRECTORY,
        env: { ...process.env, ...apiEnvironment(), ...environment },
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
        timeout: 120_000,
        windowsHide: true,
      },
    )
  } catch (error) {
    // Report standard error only: standard output may hold a token.
    const stderr =
      typeof error === 'object' && error !== null && 'stderr' in error ? String(error.stderr) : ''
    // eslint-disable-next-line preserve-caught-error -- the caught error carries standard output
    throw new Error(`${program} ${args.join(' ')} failed: ${stderr.trim()}`)
  }
}

const OPERATOR_TOKEN = /^dlo_[A-Za-z0-9_-]{43}$/
const DEVICE_TOKEN = /^dlt_[A-Za-z0-9_-]{43}$/

export type Role = 'viewer' | 'responder' | 'admin'

/** A name of its own for each operator, so that a test can run again. */
export function uniqueName(prefix: string): string {
  return `e2e-${prefix}-${randomBytes(4).toString('hex')}`
}

/** Register an operator on the API host; returns their token. */
export function addOperator(name: string, role: Role): string {
  const token = uvRun('debuglens-api', ['operators', 'add', name, '--role', role]).trim()
  if (!OPERATOR_TOKEN.test(token)) {
    throw new Error(`'debuglens-api operators add ${name}' printed no operator token`)
  }
  return token
}

/** Stop accepting an operator's token. */
export function revokeOperator(name: string): void {
  uvRun('debuglens-api', ['operators', 'revoke', name])
}

/** Register a device on the API host; returns its token. */
export function addDevice(deviceId: string): string {
  const token = uvRun('debuglens-api', ['devices', 'add', deviceId]).trim()
  if (!DEVICE_TOKEN.test(token)) {
    throw new Error(`'debuglens-api devices add ${deviceId}' printed no device token`)
  }
  return token
}

/** Send the simulator's incident story as the device with this token (gateway-01). */
export function tellIncidentStory(deviceToken: string): void {
  uvRun('debuglens-simulator', ['story', '--api-url', API_URL], { DEBUGLENS_TOKEN: deviceToken })
}

/** `GET` an operator endpoint of the API. */
export async function getJson(path: string, token: string): Promise<unknown> {
  const response = await fetch(`${API_URL}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!response.ok) {
    throw new Error(`GET ${path} answered HTTP ${String(response.status)}`)
  }
  return response.json()
}
