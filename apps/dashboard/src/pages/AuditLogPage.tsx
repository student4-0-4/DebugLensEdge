import { RefreshCw, ScrollText } from 'lucide-react'
import { useId, useState } from 'react'

import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import {
  actionWords,
  actorWords,
  detailPairs,
  outcomePresentation,
  targetWords,
} from '../features/audit-log/describeAuditEntry'
import { mayDo, useOperatorSession } from '../features/operator-session/operatorSessionContext'
import { auditLogPath, getJson, parseAuditLogPage } from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import {
  AUDIT_ACTIONS,
  type AuditEntryRecord,
  type AuditFilters,
  type AuditLogPage,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

export function AuditLogPage() {
  return (
    <>
      <PageHeader
        title="Audit log"
        description="Who administered devices and operators, what was deleted, what left this installation, and which requests were refused for an operator's role, newest first."
      />
      <RequireOperator what="audit entries">
        <AuditLogBrowser />
      </RequireOperator>
    </>
  )
}

function AuditLogBrowser() {
  const { session } = useOperatorSession()
  if (session !== null && !mayDo(session, 'read_audit_log')) {
    return (
      <EmptyState icon={ScrollText} title="Only administrators read the audit log">
        <p>
          Your role, {session.role}, does not permit reading the audit log. Operators with the admin
          role can, here or on the API host with <code>debuglens-api audit list</code>.
        </p>
        <p>
          An administrator changes roles on the API host with{' '}
          <code>debuglens-api operators set-role</code>; sign in again afterwards.
        </p>
      </EmptyState>
    )
  }
  return <AuditLog />
}

function AuditLog() {
  const [filters, setFilters] = useState<AuditFilters>({})
  const [reloadKey, setReloadKey] = useState(0)
  const path = auditLogPath(filters)
  const firstPage = useOperatorRequest(path, parseAuditLogPage, reloadKey)

  return (
    <div className="space-y-6">
      <FilterBar
        filters={filters}
        onChange={setFilters}
        onRefresh={() => {
          setReloadKey((key) => key + 1)
        }}
        refreshing={firstPage.status === 'loading'}
      />
      <Panel
        title="Audit entries"
        description="Entries are only added, never changed. Device and operator changes are made on the API host and name its account; an optional retention period removes old entries."
      >
        {firstPage.status === 'loading' ? <LoadingState label="Loading the audit log…" /> : null}
        {firstPage.status === 'failed' ? (
          <p role="alert" className="text-sm text-critical">
            The audit log could not be loaded. {firstPage.reason}
          </p>
        ) : null}
        {firstPage.status === 'ready' ? (
          <EntryList key={`${path}#${reloadKey}`} firstPage={firstPage.data} filters={filters} />
        ) : null}
      </Panel>
    </div>
  )
}

interface FilterBarProps {
  readonly filters: AuditFilters
  readonly onChange: (filters: AuditFilters) => void
  readonly onRefresh: () => void
  readonly refreshing: boolean
}

function FilterBar({ filters, onChange, onRefresh, refreshing }: FilterBarProps) {
  const actionId = useId()
  const outcomeId = useId()
  const selectClassName =
    'mt-1 block w-full rounded-lg border border-line-strong bg-surface-sunken px-2.5 py-1.5 text-sm text-fg'

  return (
    <div className="flex flex-wrap items-end gap-4">
      <div className="min-w-56">
        <label htmlFor={actionId} className="text-xs font-medium text-fg-muted">
          Action
        </label>
        <select
          id={actionId}
          className={selectClassName}
          value={filters.action ?? ''}
          onChange={(event) => {
            const action = AUDIT_ACTIONS.find((candidate) => candidate === event.target.value)
            onChange({ ...filters, action })
          }}
        >
          <option value="">All actions</option>
          {AUDIT_ACTIONS.map((action) => (
            <option key={action} value={action}>
              {actionWords(action)}
            </option>
          ))}
        </select>
      </div>
      <div className="min-w-40">
        <label htmlFor={outcomeId} className="text-xs font-medium text-fg-muted">
          Outcome
        </label>
        <select
          id={outcomeId}
          className={selectClassName}
          value={filters.outcome ?? ''}
          onChange={(event) => {
            const value = event.target.value
            onChange({
              ...filters,
              outcome: value === 'succeeded' || value === 'denied' ? value : undefined,
            })
          }}
        >
          <option value="">Any outcome</option>
          <option value="succeeded">Succeeded</option>
          <option value="denied">Denied by role</option>
        </select>
      </div>
      <Button onClick={onRefresh} disabled={refreshing}>
        <RefreshCw aria-hidden="true" className="size-4" />
        Refresh
      </Button>
    </div>
  )
}

interface EntryListProps {
  readonly firstPage: AuditLogPage
  readonly filters: AuditFilters
}

/** The first page plus every older page loaded; remounted when the filters change. */
function EntryList({ firstPage, filters }: EntryListProps) {
  const { session, fetchFn, expire } = useOperatorSession()
  const [later, setLater] = useState<readonly AuditEntryRecord[]>([])
  const [cursor, setCursor] = useState(firstPage.nextCursor)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const entries = [...firstPage.entries, ...later]

  const loadOlder = async () => {
    if (session === null || cursor === null) {
      return
    }
    setLoading(true)
    setError(null)
    const result = await getJson(auditLogPath(filters, cursor), parseAuditLogPage, {
      token: session.token,
      fetchFn,
    })
    setLoading(false)
    if (result.kind === 'ok') {
      setLater((loaded) => [...loaded, ...result.data.entries])
      setCursor(result.data.nextCursor)
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setError(result.reason)
    }
  }

  if (entries.length === 0) {
    return (
      <p className="text-sm text-fg-muted">
        {filters.action === undefined && filters.outcome === undefined
          ? 'The audit log is empty: nothing has been administered, deleted, exported, or refused yet.'
          : 'No audit entries match these filters.'}
      </p>
    )
  }
  return (
    <div className="space-y-4">
      <div className="-mx-5 overflow-x-auto px-5">
        <table className="w-full min-w-[56rem] text-left text-sm">
          <caption className="sr-only">Audit entries, newest first</caption>
          <thead className="text-xs tracking-wider text-fg-subtle uppercase">
            <tr>
              <th scope="col" className="pr-4 pb-2 font-medium">
                Time
              </th>
              <th scope="col" className="pr-4 pb-2 font-medium">
                Action
              </th>
              <th scope="col" className="pr-4 pb-2 font-medium">
                Actor
              </th>
              <th scope="col" className="pr-4 pb-2 font-medium">
                Target
              </th>
              <th scope="col" className="pr-4 pb-2 font-medium">
                Outcome
              </th>
              <th scope="col" className="pb-2 font-medium">
                Details
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {entries.map((entry) => (
              <EntryRow key={entry.sequence} entry={entry} />
            ))}
          </tbody>
        </table>
      </div>
      {error === null ? null : (
        <p role="alert" className="text-sm text-critical">
          Older entries could not be loaded. {error}
        </p>
      )}
      {cursor === null ? (
        <p className="text-xs text-fg-subtle">
          {entries.length === 1 ? 'One entry' : `${entries.length} entries`}, no older ones.
        </p>
      ) : (
        <Button
          onClick={() => {
            void loadOlder()
          }}
          disabled={loading}
        >
          {loading ? 'Loading…' : 'Load older entries'}
        </Button>
      )}
    </div>
  )
}

function EntryRow({ entry }: { readonly entry: AuditEntryRecord }) {
  const outcome = outcomePresentation(entry.outcome)
  const target = targetWords(entry)
  const details = detailPairs(entry.details)
  return (
    <tr className="align-top">
      <td className="py-2.5 pr-4 text-fg-muted">
        <time dateTime={entry.occurredAt}>{formatDateTime(entry.occurredAt)}</time>
      </td>
      <th scope="row" className="py-2.5 pr-4 font-normal text-fg">
        {actionWords(entry.action)}
        <span className="block font-mono text-xs text-fg-subtle">{entry.action}</span>
      </th>
      <td className="py-2.5 pr-4 text-fg">{actorWords(entry)}</td>
      <td className="py-2.5 pr-4 break-all text-fg-muted">{target ?? '–'}</td>
      <td className="py-2.5 pr-4">
        <StatusBadge tone={outcome.tone}>{outcome.label}</StatusBadge>
      </td>
      <td className="py-2.5 text-fg-muted">
        {details.length === 0 ? (
          '–'
        ) : (
          <dl className="space-y-0.5 text-xs">
            {details.map(([key, value]) => (
              <div key={key} className="flex gap-1.5">
                <dt className="text-fg-subtle">{key}:</dt>
                <dd className="break-all text-fg">{value}</dd>
              </div>
            ))}
          </dl>
        )}
      </td>
    </tr>
  )
}
