import { RefreshCw } from 'lucide-react'
import { useId, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { Button } from '../components/ui/Button'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import { countOf, incidentDevices, incidentHeadline } from '../features/incidents/describeIncident'
import { severityTone } from '../features/operator-session/eventSummary'
import { useOperatorSession } from '../features/operator-session/operatorSessionContext'
import {
  DEVICES_PATH,
  getJson,
  incidentsPath,
  parseDevices,
  parseIncidentPage,
  parseRules,
  RULES_PATH,
} from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import {
  SEVERITIES,
  type IncidentFilters,
  type IncidentPage,
  type IncidentRecord,
  type RuleList,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

export function IncidentsPage() {
  return (
    <>
      <PageHeader
        title="Incidents"
        description="Related findings grouped by device, time, and trace context, with root-cause hypotheses that cite their evidence. Hypotheses are advice for people: nothing is changed on devices."
      />
      <RequireOperator what="incidents">
        <IncidentBrowser />
      </RequireOperator>
    </>
  )
}

function IncidentBrowser() {
  const [searchParams] = useSearchParams()
  const [filters, setFilters] = useState<IncidentFilters>(() => ({
    deviceId: searchParams.get('device_id') ?? undefined,
  }))
  const [reloadKey, setReloadKey] = useState(0)
  const devices = useOperatorRequest(DEVICES_PATH, parseDevices, reloadKey)
  const path = incidentsPath(filters)
  const firstPage = useOperatorRequest(path, parseIncidentPage, reloadKey)
  const rules = useOperatorRequest(RULES_PATH, parseRules, reloadKey)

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
      <Panel
        title="Incidents"
        description="Newest first. An incident holds findings of one device that occurred close together, and findings of any devices whose evidence shares a trace."
      >
        {firstPage.status === 'loading' ? <LoadingState label="Loading incidents…" /> : null}
        {firstPage.status === 'failed' ? (
          <p role="alert" className="text-sm text-critical">
            The incidents could not be loaded. {firstPage.reason}
          </p>
        ) : null}
        {firstPage.status === 'ready' ? (
          <IncidentList
            key={`${path}#${String(reloadKey)}`}
            firstPage={firstPage.data}
            filters={filters}
            rules={rules.status === 'ready' ? rules.data : null}
          />
        ) : null}
      </Panel>
    </div>
  )
}

interface FilterBarProps {
  readonly filters: IncidentFilters
  readonly deviceIds: readonly string[]
  readonly onChange: (filters: IncidentFilters) => void
  readonly onRefresh: () => void
  readonly refreshing: boolean
}

function FilterBar({ filters, deviceIds, onChange, onRefresh, refreshing }: FilterBarProps) {
  const deviceId = useId()
  const severityId = useId()
  const selectClassName =
    'mt-1 block w-full rounded-lg border border-line-strong bg-surface-sunken px-2.5 py-1.5 text-sm text-fg'
  const devices =
    filters.deviceId === undefined || deviceIds.includes(filters.deviceId)
      ? deviceIds
      : [...deviceIds, filters.deviceId]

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
          {devices.map((id) => (
            <option key={id} value={id}>
              {id}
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

interface IncidentListProps {
  readonly firstPage: IncidentPage
  readonly filters: IncidentFilters
  /** The loaded detection rules; `null` while they load or when they cannot be read. */
  readonly rules: RuleList | null
}

/** The first page plus every page loaded with "Load more"; remounted when the filters change. */
function IncidentList({ firstPage, filters, rules }: IncidentListProps) {
  const { session, fetchFn, expire } = useOperatorSession()
  const [later, setLater] = useState<readonly IncidentRecord[]>([])
  const [cursor, setCursor] = useState(firstPage.nextCursor)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const incidents = [...firstPage.incidents, ...later]

  const loadMore = async () => {
    if (session === null || cursor === null) {
      return
    }
    setLoading(true)
    setError(null)
    const result = await getJson(incidentsPath(filters, cursor), parseIncidentPage, {
      token: session.token,
      fetchFn,
    })
    setLoading(false)
    if (result.kind === 'ok') {
      setLater((loaded) => [...loaded, ...result.data.incidents])
      setCursor(result.data.nextCursor)
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setError(result.reason)
    }
  }

  if (incidents.length === 0) {
    const filtered = filters.deviceId !== undefined || filters.minSeverity !== undefined
    return <NoIncidents rules={rules} filtered={filtered} />
  }
  return (
    <div className="space-y-4">
      <ol className="space-y-3" aria-label="Incidents">
        {incidents.map((incident) => (
          <IncidentItem key={incident.incidentId} incident={incident} />
        ))}
      </ol>
      {error === null ? null : (
        <p role="alert" className="text-sm text-critical">
          More incidents could not be loaded. {error}
        </p>
      )}
      {cursor === null ? (
        <p className="text-xs text-fg-subtle">
          {incidents.length === 1 ? 'One incident' : `${String(incidents.length)} incidents`}, no
          older ones.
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

interface NoIncidentsProps {
  readonly rules: RuleList | null
  readonly filtered: boolean
}

/** Why the list is empty, as far as the loaded rules tell, and how to see an example. */
function NoIncidents({ rules, filtered }: NoIncidentsProps) {
  const active =
    rules === null
      ? null
      : rules.rules.filter((rule) => rule.enabled).length +
        rules.anomalyDetectors.filter((detector) => detector.enabled).length
  const rulesLink = (
    <Link to="/rules" className="text-accent underline-offset-2 hover:underline">
      Rules
    </Link>
  )
  return (
    <div className="space-y-2 text-sm text-fg-muted">
      <p>
        No incidents match these filters. Incidents appear when the detection rules record findings.
      </p>
      {rules !== null && !rules.configured ? (
        <p>
          <strong className="font-semibold text-fg">No detection rules are loaded</strong>, so the
          API records no findings and no incidents. Start the API with{' '}
          <code>DEBUGLENS_API_RULES_DIR</code> set to a directory of rule files, for example{' '}
          <code>examples/rules</code>; the {rulesLink} page shows what is loaded.
        </p>
      ) : null}
      {rules?.configured === true && active === 0 ? (
        <p>
          <strong className="font-semibold text-fg">
            No detection rule or anomaly detector is enabled
          </strong>
          , so no findings are recorded. The {rulesLink} page lists the loaded rules.
        </p>
      ) : null}
      <p>
        The absence of incidents here does <strong className="font-semibold text-fg">not</strong>{' '}
        mean that your devices are healthy or secure: only the loaded rules are checked, on the
        events that devices send.
      </p>
      {filtered ? null : (
        <p>
          To see an example incident, let the simulator tell its story:{' '}
          <code>uv run debuglens-simulator story</code> in the repository, with the example rules
          loaded. The simulator&apos;s README explains the device token it needs.
        </p>
      )}
    </div>
  )
}

function IncidentItem({ incident }: { readonly incident: IncidentRecord }) {
  const sameMoment = incident.firstSeenAt === incident.lastSeenAt
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={severityTone[incident.severity]}>{incident.severity}</StatusBadge>
        <h3 className="text-sm font-semibold text-fg">
          <Link
            to={`/incidents/${encodeURIComponent(incident.incidentId)}`}
            className="underline-offset-2 hover:underline"
          >
            {incidentHeadline(incident)}
          </Link>
        </h3>
        <time dateTime={incident.updatedAt} className="ml-auto text-xs text-fg-muted">
          {formatDateTime(incident.updatedAt)}
        </time>
      </div>
      <p className="mt-2 text-sm text-fg-muted">
        {incidentDevices(incident)}: {countOf(incident.findingCount, 'finding')},{' '}
        {sameMoment ? (
          <>
            at <time dateTime={incident.firstSeenAt}>{formatDateTime(incident.firstSeenAt)}</time>
          </>
        ) : (
          <>
            from <time dateTime={incident.firstSeenAt}>{formatDateTime(incident.firstSeenAt)}</time>{' '}
            to <time dateTime={incident.lastSeenAt}>{formatDateTime(incident.lastSeenAt)}</time>
          </>
        )}
        .{' '}
        {incident.hypothesisCount === 0
          ? 'No hypotheses.'
          : `${capitalize(countOf(incident.hypothesisCount, 'hypothesis', 'hypotheses'))}.`}
      </p>
    </li>
  )
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}
