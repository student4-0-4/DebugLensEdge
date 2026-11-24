import { checkHealth, type HealthCheckResult } from './healthClient'
import type { ApiHealthSnapshot } from './types'

export const DEFAULT_POLL_INTERVAL_MS = 10_000
export const DEFAULT_TIMEOUT_MS = 5_000

export interface ApiHealthMonitorOptions {
  readonly healthUrl: string
  readonly intervalMs?: number | undefined
  readonly timeoutMs?: number | undefined
  readonly fetchFn?: typeof fetch | undefined
  readonly now?: (() => number) | undefined
}

const INITIAL_SNAPSHOT: ApiHealthSnapshot = {
  status: 'connecting',
  checking: false,
  lastCheckedAt: null,
  health: null,
  latencyMs: null,
  problem: null,
}

function snapshotFor(
  result: Exclude<HealthCheckResult, { kind: 'aborted' }>,
  checkedAt: Date,
): ApiHealthSnapshot {
  switch (result.kind) {
    case 'healthy':
      return {
        status: 'connected',
        checking: false,
        lastCheckedAt: checkedAt,
        health: result.health,
        latencyMs: result.latencyMs,
        problem: null,
      }
    case 'unreachable':
      return {
        status: 'disconnected',
        checking: false,
        lastCheckedAt: checkedAt,
        health: null,
        latencyMs: null,
        problem: result.reason,
      }
    case 'invalid':
      return {
        status: 'error',
        checking: false,
        lastCheckedAt: checkedAt,
        health: null,
        latencyMs: null,
        problem: result.reason,
      }
  }
}

/**
 * Polls the API liveness endpoint and exposes the connection state as an
 * external store (`subscribe` / `getSnapshot`, as used by
 * `useSyncExternalStore`). Framework-agnostic and fully testable.
 *
 * Only one check is in flight at a time; a newer check supersedes an older
 * one. Background checks never flip a connected dashboard to "connecting", so
 * the status does not flicker; a manual check after a failure does.
 */
export class ApiHealthMonitor {
  readonly healthUrl: string
  readonly intervalMs: number
  readonly #timeoutMs: number
  readonly #fetchFn: typeof fetch | undefined
  readonly #now: (() => number) | undefined
  readonly #listeners = new Set<() => void>()
  #snapshot: ApiHealthSnapshot = INITIAL_SNAPSHOT
  #running = false
  #timer: ReturnType<typeof setTimeout> | undefined
  #inFlight: AbortController | undefined

  constructor(options: ApiHealthMonitorOptions) {
    this.healthUrl = options.healthUrl
    this.intervalMs = options.intervalMs ?? DEFAULT_POLL_INTERVAL_MS
    this.#timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS
    this.#fetchFn = options.fetchFn
    this.#now = options.now
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener)
    return () => {
      this.#listeners.delete(listener)
    }
  }

  readonly getSnapshot = (): ApiHealthSnapshot => this.#snapshot

  /** Start polling: check immediately, then every `intervalMs`. */
  start(): void {
    if (this.#running) {
      return
    }
    this.#running = true
    void this.#check('automatic')
  }

  /** Stop polling and cancel any check in flight. */
  stop(): void {
    this.#running = false
    clearTimeout(this.#timer)
    this.#timer = undefined
    this.#inFlight?.abort()
    this.#inFlight = undefined
    if (this.#snapshot.checking) {
      this.#update({ checking: false })
    }
  }

  /** Check right away (for example from a "Check now" button). */
  checkNow(): Promise<void> {
    return this.#check('manual')
  }

  async #check(trigger: 'automatic' | 'manual'): Promise<void> {
    clearTimeout(this.#timer)
    this.#timer = undefined
    this.#inFlight?.abort()
    const controller = new AbortController()
    this.#inFlight = controller

    const reconnecting = trigger === 'manual' && this.#snapshot.status !== 'connected'
    this.#update(reconnecting ? { checking: true, status: 'connecting' } : { checking: true })

    const result = await checkHealth({
      url: this.healthUrl,
      timeoutMs: this.#timeoutMs,
      signal: controller.signal,
      fetchFn: this.#fetchFn,
      now: this.#now,
    })
    if (result.kind === 'aborted' || this.#inFlight !== controller) {
      return // superseded by a newer check, or stopped
    }
    this.#inFlight = undefined
    this.#update(snapshotFor(result, new Date()))

    if (this.#running) {
      this.#timer = setTimeout(() => {
        void this.#check('automatic')
      }, this.intervalMs)
    }
  }

  #update(patch: Partial<ApiHealthSnapshot>): void {
    this.#snapshot = { ...this.#snapshot, ...patch }
    for (const listener of this.#listeners) {
      listener()
    }
  }
}
