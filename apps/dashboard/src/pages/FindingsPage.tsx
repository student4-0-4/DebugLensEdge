import { RefreshCw } from 'lucide-react'
import { useId, useState } from 'react'
import { useSearchParams } from 'react-router'

import { Button } from '../components/ui/Button'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import { severityTone } from '../features/operator-session/eventSummary'
import { EventItem } from '../features/operator-session/EventItem'
import { useOperatorSession } from '../features/operator-session/operatorSessionContext'
import {
  DEVICES_PATH,
  findingPath,
  findingsPath,
  getJson,
  parseDevices,
  parseFindingDetail,
  parseFindingPage,
  parseRules,
  RULES_PATH,
} from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import {
  SEVERITIES,
  type EventRecord,
  type FindingFilters,
  type FindingPage,
  type FindingRecord,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

export function FindingsPage() {
  return (
    <>
      <PageHeader
        title="Findings"
        description="What the detection rules found in stored events, newest first. Findings are advice for people: nothing is changed on devices."
      />
      <RequireOperator what="findings">
        <FindingBrowser />
      </RequireOperator>
    </>
  )
}

function FindingBrowser() {
  const [searchParams] = useSearchParams()
  const [filters, setFilters] = useState<FindingFilters>(() => ({
    ruleId: searchParams.get('rule_id') ?? undefined,
    deviceId: searchParams.get('device_id') ?? undefined,
  }))
  const [reloadKey, setReloadKey] = useState(0)
  const rules = useOperatorRequest(RULES_PATH, parseRules, reloadKey)
  const devices = useOperatorRequest(DEVICES_PATH, parseDevices, reloadKey)
  const path = findingsPath(filters)
  const firstPage = useOperatorRequest(path, parseFindingPage, reloadKey)

  return (
    <div className="space-y-6">
      <FilterBar
        filters={filters}
        ruleOptions={
          rules.status === 'ready'
            ? rules.data.rules.map((rule) => ({ value: rule.ruleId, label: rule.title }))
            : []
        }
        deviceIds={devices.status === 'ready' ? devices.data.map((d) => d.deviceId) : []}
        onChange={setFilters}
        onRefresh={() => {
          setReloadKey((key) => key + 1)
        }}
        refreshing={firstPage.status === 'loading'}
      />
      <Panel
        title="Findings"
        description="Newest first. A finding groups one rule's matches on one device."
      >
        {firstPage.status === 'loading' ? <LoadingState label="Loading findings…" /> : null}
        {firstPage.status === 'failed' ? (
          <p role="alert" className="text-sm text-critical">
            The findings could not be loaded. {firstPage.reason}
          </p>
        ) : null}
        {firstPage.status === 'ready' ? (
          <FindingList
            key={`${path}#${String(reloadKey)}`}
            firstPage={firstPage.data}
            filters={filters}
          />
        ) : null}
      </Panel>
    </div>
  )
}

interface Option {
  readonly value: string
  readonly label: string
}

interface FilterBarProps {
  readonly filters: FindingFilters
  readonly ruleOptions: readonly Option[]
  readonly deviceIds: readonly string[]
  readonly onChange: (filters: FindingFilters) => void
  readonly onRefresh: () => void
  readonly refreshing: boolean
}

function FilterBar({
  filters,
  ruleOptions,
  deviceIds,
  onChange,
  onRefresh,
  refreshing,
}: FilterBarProps) {
  const ruleId = useId()
  const deviceId = useId()
  const severityId = useId()
  const selectClassName =
    'mt-1 block w-full rounded-lg border border-line-strong bg-surface-sunken px-2.5 py-1.5 text-sm text-fg'
  // A rule named in the address may no longer be loaded; keep it selectable.
  const rules =
    filters.ruleId === undefined || ruleOptions.some((option) => option.value === filters.ruleId)
      ? ruleOptions
      : [...ruleOptions, { value: filters.ruleId, label: `${filters.ruleId} (not loaded)` }]
  const devices =
    filters.deviceId === undefined || deviceIds.includes(filters.deviceId)
      ? deviceIds
      : [...deviceIds, filters.deviceId]

  return (
    <div className="flex flex-wrap items-end gap-4">
      <div className="min-w-56">
        <label htmlFor={ruleId} className="text-xs font-medium text-fg-muted">
          Rule
        </label>
        <select
          id={ruleId}
          className={selectClassName}
          value={filters.ruleId ?? ''}
          onChange={(event) => {
            onChange({ ...filters, ruleId: event.target.value || undefined })
          }}
        >
          <option value="">All rules</option>
          {rules.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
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

interface FindingListProps {
  readonly firstPage: FindingPage
  readonly filters: FindingFilters
}

/** The first page plus every page loaded with "Load more"; remounted when the filters change. */
function FindingList({ firstPage, filters }: FindingListProps) {
  const { session, fetchFn, expire } = useOperatorSession()
  const [later, setLater] = useState<readonly FindingRecord[]>([])
  const [cursor, setCursor] = useState(firstPage.nextCursor)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const findings = [...firstPage.findings, ...later]

  const loadMore = async () => {
    if (session === null || cursor === null) {
      return
    }
    setLoading(true)
    setError(null)
    const result = await getJson(findingsPath(filters, cursor), parseFindingPage, {
      token: session.token,
      fetchFn,
    })
    setLoading(false)
    if (result.kind === 'ok') {
      setLater((loaded) => [...loaded, ...result.data.findings])
      setCursor(result.data.nextCursor)
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setError(result.reason)
    }
  }

  if (findings.length === 0) {
    return (
      <p className="text-sm text-fg-muted">
        No findings match these filters. Findings appear when stored events match an enabled rule;
        the Rules page lists the rules that are loaded.
      </p>
    )
  }
  return (
    <div className="space-y-4">
      <ol className="space-y-3" aria-label="Findings">
        {findings.map((finding) => (
          <FindingItem key={finding.findingId} finding={finding} />
        ))}
      </ol>
      {error === null ? null : (
        <p role="alert" className="text-sm text-critical">
          More findings could not be loaded. {error}
        </p>
      )}
      {cursor === null ? (
        <p className="text-xs text-fg-subtle">
          {findings.length === 1 ? 'One finding' : `${String(findings.length)} findings`}, no older
          ones.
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

type EvidenceState =
  | { readonly status: 'idle' }
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly events: readonly EventRecord[] }
  | { readonly status: 'failed'; readonly reason: string }

function evidenceCount(count: number): string {
  if (count === 0) {
    return 'no evidence events left (they were deleted)'
  }
  return count === 1 ? 'one evidence event' : `${String(count)} evidence events`
}

function FindingItem({ finding }: { readonly finding: FindingRecord }) {
  const { session, fetchFn, expire } = useOperatorSession()
  const evidenceId = useId()
  const [open, setOpen] = useState(false)
  const [evidence, setEvidence] = useState<EvidenceState>({ status: 'idle' })

  const loadEvidence = async () => {
    if (session === null) {
      return
    }
    setEvidence({ status: 'loading' })
    const result = await getJson(findingPath(finding.findingId), parseFindingDetail, {
      token: session.token,
      fetchFn,
    })
    if (result.kind === 'ok') {
      setEvidence({ status: 'ready', events: result.data.evidence })
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setEvidence({ status: 'failed', reason: result.reason })
    } else {
      setEvidence({ status: 'idle' })
    }
  }

  const sameMoment = finding.firstSeenAt === finding.lastSeenAt
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={severityTone[finding.severity]}>{finding.severity}</StatusBadge>
        <h3 className="text-sm font-semibold text-fg">{finding.title}</h3>
        <span className="font-mono text-xs text-fg-subtle">{finding.ruleId}</span>
        <time dateTime={finding.createdAt} className="ml-auto text-xs text-fg-muted">
          {formatDateTime(finding.createdAt)}
        </time>
      </div>
      <p className="mt-2 text-sm text-fg-muted">
        Device <span className="font-mono">{finding.deviceId}</span>:{' '}
        {evidenceCount(finding.eventCount)},{' '}
        {sameMoment ? (
          <>
            at <time dateTime={finding.firstSeenAt}>{formatDateTime(finding.firstSeenAt)}</time>
          </>
        ) : (
          <>
            from <time dateTime={finding.firstSeenAt}>{formatDateTime(finding.firstSeenAt)}</time>{' '}
            to <time dateTime={finding.lastSeenAt}>{formatDateTime(finding.lastSeenAt)}</time>
          </>
        )}
        .
      </p>
      <div className="mt-2">
        <Button
          aria-expanded={open}
          aria-controls={evidenceId}
          onClick={() => {
            const opening = !open
            setOpen(opening)
            if (opening && evidence.status !== 'ready') {
              void loadEvidence()
            }
          }}
        >
          {open ? 'Hide evidence' : 'Show evidence'}
        </Button>
      </div>
      {open ? (
        <div id={evidenceId} className="mt-3">
          {evidence.status === 'loading' ? <LoadingState label="Loading evidence…" /> : null}
          {evidence.status === 'failed' ? (
            <p role="alert" className="text-sm text-critical">
              The evidence could not be loaded. {evidence.reason}
            </p>
          ) : null}
          {evidence.status === 'ready' && evidence.events.length === 0 ? (
            <p className="text-sm text-fg-muted">
              The evidence events are no longer stored (retention or deletion).
            </p>
          ) : null}
          {evidence.status === 'ready' && evidence.events.length > 0 ? (
            <ol className="space-y-3" aria-label={`Evidence of ${finding.title}`}>
              {evidence.events.map((event) => (
                <EventItem key={event.eventId} event={event} />
              ))}
            </ol>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}
