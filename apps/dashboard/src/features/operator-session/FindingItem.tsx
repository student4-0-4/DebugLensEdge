import { useId, useState } from 'react'

import { Button } from '../../components/ui/Button'
import { LoadingState } from '../../components/ui/LoadingState'
import { StatusBadge } from '../../components/ui/StatusBadge'
import { formatDateTime } from '../../lib/format'
import { AnomalyAssessmentView } from '../anomalies/AnomalyAssessmentView'
import { severityTone } from './eventSummary'
import { EventItem } from './EventItem'
import { useOperatorSession } from './operatorSessionContext'
import { findingPath, getJson, parseFindingDetail } from './queryClient'
import type { EvidenceRecord, FindingRecord } from './types'

type EvidenceState =
  | { readonly status: 'idle' }
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly events: readonly EvidenceRecord[] }
  | { readonly status: 'failed'; readonly reason: string }

function evidenceCount(count: number): string {
  if (count === 0) {
    return 'no evidence events left (they were deleted)'
  }
  return count === 1 ? 'one evidence event' : `${String(count)} evidence events`
}

/** One finding: rule or anomaly detector, device, evidence span, and its evidence on request. */
export function FindingItem({ finding }: { readonly finding: FindingRecord }) {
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
        {finding.kind === 'anomaly' ? (
          <StatusBadge tone="info">Statistical anomaly</StatusBadge>
        ) : null}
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
                <EventItem key={event.eventId} event={event}>
                  {event.anomaly === null ? null : (
                    <AnomalyAssessmentView assessment={event.anomaly} />
                  )}
                </EventItem>
              ))}
            </ol>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}
