/** Payload of `GET /api/v1/health/live` (contract: docs/api/contracts.md). */
export interface HealthLiveResponse {
  readonly status: 'ok'
  readonly service: 'debuglens-api'
  readonly version: string
}

/**
 * Connection state shown to users.
 *
 * - `connecting`: no result yet (first check, or a manual re-check after a failure)
 * - `connected`: the API answered with a valid health payload
 * - `disconnected`: the API could not be reached (network error, CORS, timeout)
 * - `error`: the API was reached but answered unexpectedly (HTTP error, bad payload)
 */
export type ConnectionStatus = 'connecting' | 'connected' | 'disconnected' | 'error'

export interface ApiHealthSnapshot {
  readonly status: ConnectionStatus
  /** A check is in flight. */
  readonly checking: boolean
  readonly lastCheckedAt: Date | null
  /** Last valid payload; only set while `connected`. */
  readonly health: HealthLiveResponse | null
  /** Round-trip time of the last successful check. */
  readonly latencyMs: number | null
  /** Human-readable reason while `disconnected` or `error`. */
  readonly problem: string | null
}
