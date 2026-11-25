import { RefreshCw } from 'lucide-react'
import { useId, useState } from 'react'

import { Button } from '../components/ui/Button'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import { severityTone } from '../features/operator-session/eventSummary'
import { useOperatorSession } from '../features/operator-session/operatorSessionContext'
import {
  DEVICES_PATH,
  eventsPath,
  getJson,
  parseDevices,
  parseEventPage,
} from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import {
  EVENT_KINDS,
  SEVERITIES,
  type EventFilters,
  type EventPage,
  type EventRecord,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

export function EventsPage() {
  return (
    <>
      <PageHeader
        title="Events"
        description="Telemetry, application logs, and security events stored by this installation, newest first."
      />
      <RequireOperator what="events">
        <EventBrowser />
      </RequireOperator>
    </>
  )
}

function EventBrowser() {
  const [filters, setFilters] = useState<EventFilters>({})
  const [reloadKey, setReloadKey] = useState(0)
  const devices = useOperatorRequest(DEVICES_PATH, parseDevices, reloadKey)
  const path = eventsPath(filters)
  const firstPage = useOperatorRequest(path, parseEventPage, reloadKey)

  return (
    <div className="space-y-6">
      <FilterBar
        filters={filters}
        deviceIds={devices.status === 'ready' ? devices.data.map((d) => d.deviceId) : []}
        onChange={setFilters}
        onRefresh={() => {
          setReloadKey((key) => key + 1)
        }}
        refreshing={firstPage.status === 'loading'}
      />
      <Panel title="Stored events" description="Newest first by the time they occurred.">
        {firstPage.status === 'loading' ? <LoadingState label="Loading events…" /> : null}
        {firstPage.status === 'failed' ? (
          <p role="alert" className="text-sm text-critical">
            The events could not be loaded. {firstPage.reason}
          </p>
        ) : null}
        {firstPage.status === 'ready' ? (
          <EventList key={`${path}#${reloadKey}`} firstPage={firstPage.data} filters={filters} />
        ) : null}
      </Panel>
    </div>
  )
}

interface FilterBarProps {
  readonly filters: EventFilters
  readonly deviceIds: readonly string[]
  readonly onChange: (filters: EventFilters) => void
  readonly onRefresh: () => void
  readonly refreshing: boolean
}

function FilterBar({ filters, deviceIds, onChange, onRefresh, refreshing }: FilterBarProps) {
  const deviceId = useId()
  const kindId = useId()
  const severityId = useId()
  const selectClassName =
    'mt-1 block w-full rounded-lg border border-line-strong bg-surface-sunken px-2.5 py-1.5 text-sm text-fg'

  return (
    <div className="flex flex-wrap items-end gap-4">
      <div className="min-w-48">
        <label htmlFor={deviceId} className="text-xs font-medium text-fg-muted">
          Device
        </label>
        <select
          id={deviceId}
          className={selectClassName}
          value={filters.deviceId ?? ''}
          onChange={(event) => {
            onChange({ ...filters, deviceId: event.target.value || undefined })
          }}
        >
          <option value="">All devices</option>
          {deviceIds.map((id) => (
            <option key={id} value={id}>
              {id}
            </option>
          ))}
        </select>
      </div>
      <div className="min-w-36">
        <label htmlFor={kindId} className="text-xs font-medium text-fg-muted">
          Kind
        </label>
        <select
          id={kindId}
          className={selectClassName}
          value={filters.kind ?? ''}
          onChange={(event) => {
            const kind = EVENT_KINDS.find((candidate) => candidate === event.target.value)
            onChange({ ...filters, kind })
          }}
        >
          <option value="">All kinds</option>
          {EVENT_KINDS.map((kind) => (
            <option key={kind} value={kind}>
              {kind}
            </option>
          ))}
        </select>
      </div>
      <div className="min-w-36">
        <label htmlFor={severityId} className="text-xs font-medium text-fg-muted">
          Minimum severity
        </label>
        <select
          id={severityId}
          className={selectClassName}
          value={filters.minSeverity ?? ''}
          onChange={(event) => {
            const minSeverity = SEVERITIES.find((candidate) => candidate === event.target.value)
            onChange({ ...filters, minSeverity })
          }}
        >
          <option value="">Any severity</option>
          {SEVERITIES.map((severity) => (
            <option key={severity} value={severity}>
              {severity}
            </option>
          ))}
        </select>
      </div>
      <Button onClick={onRefresh} disabled={refreshing}>
        <RefreshCw aria-hidden="true" className="size-4" />
        Refresh
      </Button>
    </div>
  )
}

interface EventListProps {
  readonly firstPage: EventPage
  readonly filters: EventFilters
}

/** The first page plus every page loaded with "Load more"; remounted when the filters change. */
function EventList({ firstPage, filters }: EventListProps) {
  const { session, fetchFn, expire } = useOperatorSession()
  const [later, setLater] = useState<readonly EventRecord[]>([])
  const [cursor, setCursor] = useState(firstPage.nextCursor)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const events = [...firstPage.events, ...later]

  const loadMore = async () => {
    if (session === null || cursor === null) {
      return
    }
    setLoading(true)
    setError(null)
    const result = await getJson(eventsPath(filters, cursor), parseEventPage, {
      token: session.token,
      fetchFn,
    })
    setLoading(false)
    if (result.kind === 'ok') {
      setLater((loaded) => [...loaded, ...result.data.events])
      setCursor(result.data.nextCursor)
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setError(result.reason)
    }
  }

  if (events.length === 0) {
    return (
      <p className="text-sm text-fg-muted">
        No stored events match these filters. Devices send events to{' '}
        <code>POST /api/v1/events</code>, directly or through the MQTT bridge.
      </p>
    )
  }
  return (
    <div className="space-y-4">
      <ol className="space-y-3" aria-label="Stored events">
        {events.map((event) => (
          <EventItem key={event.eventId} event={event} />
        ))}
      </ol>
      {error === null ? null : (
        <p role="alert" className="text-sm text-critical">
          More events could not be loaded. {error}
        </p>
      )}
      {cursor === null ? (
        <p className="text-xs text-fg-subtle">
          {events.length === 1 ? 'One event' : `${events.length} events`}, no older ones.
        </p>
      ) : (
        <Button
          onClick={() => {
            void loadMore()
          }}
          disabled={loading}
        >
          {loading ? 'Loading…' : 'Load more'}
        </Button>
      )}
    </div>
  )
}

function EventItem({ event }: { readonly event: EventRecord }) {
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={severityTone[event.severity]}>{event.severity}</StatusBadge>
        <span className="font-mono text-sm text-fg">{event.name}</span>
        <span className="text-xs text-fg-subtle">{event.kind}</span>
        <time dateTime={event.occurredAt} className="ml-auto text-xs text-fg-muted">
          {formatDateTime(event.occurredAt)}
        </time>
      </div>
      <p className="mt-2 text-sm break-words text-fg-muted">{event.summary}</p>
      <p className="mt-1 text-xs text-fg-subtle">
        Device <span className="font-mono">{event.deviceId}</span>, received{' '}
        <time dateTime={event.receivedAt}>{formatDateTime(event.receivedAt)}</time>
      </p>
      <details className="mt-2">
        <summary className="cursor-pointer text-xs text-accent">Event JSON</summary>
        <pre className="mt-2 overflow-x-auto rounded-md bg-surface-sunken p-3 font-mono text-xs text-fg-muted">
          {JSON.stringify(event.document, null, 2)}
        </pre>
      </details>
    </li>
  )
}
