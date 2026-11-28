import { ArrowLeft, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router'

import { Button } from '../components/ui/Button'
import { Detail } from '../components/ui/Detail'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge, type StatusTone } from '../components/ui/StatusBadge'
import {
  BASIS_EXPLANATIONS,
  BASIS_LABELS,
  describeHypothesis,
  joinWords,
} from '../features/incidents/describeHypothesis'
import { AiAnalysisPanel } from '../features/ai-analysis/AiAnalysisPanel'
import { CapsuleExport } from '../features/incidents/CapsuleExport'
import { countOf, deviceList, incidentHeadline } from '../features/incidents/describeIncident'
import { severityTone } from '../features/operator-session/eventSummary'
import { EventItem } from '../features/operator-session/EventItem'
import { FindingItem } from '../features/operator-session/FindingItem'
import { incidentPath, parseIncidentDetail } from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import type {
  EventRecord,
  FindingRecord,
  HypothesisBasis,
  HypothesisRecord,
  IncidentDetail,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

const BASIS_TONES: Readonly<Record<HypothesisBasis, StatusTone>> = {
  declared: 'info',
  trace: 'info',
  time: 'neutral',
}

export function IncidentPage() {
  return (
    <>
      <PageHeader
        title="Incident"
        description="Related findings, hypotheses about where they started, and the evidence those hypotheses cite. Hypotheses are advice for people: nothing is changed on devices."
      />
      <RequireOperator what="incidents">
        <IncidentView />
      </RequireOperator>
    </>
  )
}

function IncidentView() {
  const { incidentId = '' } = useParams()
  const [reloadKey, setReloadKey] = useState(0)
  const request = useOperatorRequest(incidentPath(incidentId), parseIncidentDetail, reloadKey)

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <Link
          to="/incidents"
          className="inline-flex items-center gap-1.5 text-sm text-accent underline-offset-2 hover:underline"
        >
          <ArrowLeft aria-hidden="true" className="size-4" />
          All incidents
        </Link>
        <Button
          onClick={() => {
            setReloadKey((key) => key + 1)
          }}
          disabled={request.status === 'loading'}
        >
          <RefreshCw aria-hidden="true" className="size-4" />
          Refresh
        </Button>
      </div>
      {request.status === 'loading' ? <LoadingState label="Loading the incident…" /> : null}
      {request.status === 'failed' ? (
        <p role="alert" className="text-sm text-critical">
          The incident could not be loaded. {request.reason} An incident disappears when a device
          whose findings it holds is deleted.
        </p>
      ) : null}
      {request.status === 'ready' ? (
        <IncidentDetails incident={request.data} requestedId={incidentId} />
      ) : null}
    </div>
  )
}

interface IncidentDetailsProps {
  readonly incident: IncidentDetail
  readonly requestedId: string
}

function IncidentDetails({ incident, requestedId }: IncidentDetailsProps) {
  const findings = new Map(incident.findings.map((finding) => [finding.findingId, finding]))
  const cited = new Map(incident.citedEvents.map((event) => [event.eventId, event]))
  const address = `/incidents/${encodeURIComponent(incident.incidentId)}`
  return (
    <>
      {incident.incidentId === requestedId ? null : (
        <p role="status" className="text-sm text-fg-muted">
          The incident you opened was merged into this one when a later finding related them. This
          incident&apos;s own address is{' '}
          <Link to={address} className="text-accent underline-offset-2 hover:underline">
            {address}
          </Link>
          .
        </p>
      )}
      <Panel
        title={incidentHeadline(incident)}
        actions={
          <StatusBadge tone={severityTone[incident.severity]}>{incident.severity}</StatusBadge>
        }
      >
        <dl className="grid gap-4 sm:grid-cols-2">
          <Detail term="Devices" value={deviceList(incident)} mono />
          <Detail term="First evidence" value={formatDateTime(incident.firstSeenAt)} />
          <Detail term="Latest evidence" value={formatDateTime(incident.lastSeenAt)} />
          <Detail term="Findings" value={String(incident.findingCount)} />
          <Detail term="Last changed" value={formatDateTime(incident.updatedAt)} />
        </dl>
      </Panel>
      <CapsuleExport incidentId={incident.incidentId} />
      <Panel
        title="Hypotheses"
        description="Where the incident may have started, strongest first. Each one cites the events it rests on; none is a verdict."
      >
        {incident.hypotheses.length === 0 ? (
          <p className="text-sm text-fg-muted">
            No hypotheses: nothing relates these findings by a declared relation, a trace, or their
            order in time.
          </p>
        ) : (
          <ol className="space-y-3" aria-label="Hypotheses">
            {incident.hypotheses.map((hypothesis) => (
              <HypothesisItem
                key={hypothesis.rank}
                hypothesis={hypothesis}
                findings={findings}
                cited={cited}
              />
            ))}
          </ol>
        )}
      </Panel>
      <AiAnalysisPanel incident={incident} findings={findings} />
      <Panel title="Findings" description="The findings this incident holds, earliest first.">
        <ol className="space-y-3" aria-label="Findings of this incident">
          {incident.findings.map((finding) => (
            <FindingItem key={finding.findingId} finding={finding} />
          ))}
        </ol>
        {incident.findingCount > incident.findings.length ? (
          <p className="mt-3 text-xs text-fg-subtle">
            Showing the first {String(incident.findings.length)} of {String(incident.findingCount)}{' '}
            findings.
          </p>
        ) : null}
      </Panel>
      <TraceContext incident={incident} findings={findings} />
    </>
  )
}

interface HypothesisItemProps {
  readonly hypothesis: HypothesisRecord
  readonly findings: ReadonlyMap<string, FindingRecord>
  readonly cited: ReadonlyMap<string, EventRecord>
}

function HypothesisItem({ hypothesis, findings, cited }: HypothesisItemProps) {
  const words = describeHypothesis(hypothesis, findings)
  const events = hypothesis.evidenceEventIds.flatMap((eventId) => {
    const event = cited.get(eventId)
    return event === undefined ? [] : [event]
  })
  const gone = hypothesis.evidenceEventIds.length - events.length
  const relation = hypothesis.relation
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={BASIS_TONES[hypothesis.basis]}>
          {BASIS_LABELS[hypothesis.basis]}
        </StatusBadge>
        <h3 className="text-sm font-semibold text-fg">{words.title}</h3>
        {words.causeAt === null ? null : (
          <time dateTime={words.causeAt} className="ml-auto text-xs text-fg-muted">
            {formatDateTime(words.causeAt)}
          </time>
        )}
      </div>
      <p className="mt-2 text-sm text-fg">{words.statement}</p>
      {relation?.description ? (
        <p className="mt-1 text-sm whitespace-pre-line text-fg-muted">{relation.description}</p>
      ) : null}
      <p className="mt-2 text-xs text-fg-subtle">
        {BASIS_EXPLANATIONS[hypothesis.basis]}
        {relation === null ? null : (
          <>
            {' '}
            Hypothesis rule <span className="font-mono">{relation.ruleId}</span>.
          </>
        )}
      </p>
      <details className="mt-2">
        <summary className="cursor-pointer text-xs text-accent">
          Cited evidence ({countOf(hypothesis.evidenceEventIds.length, 'event')})
        </summary>
        {events.length > 0 ? (
          <ol className="mt-2 space-y-3" aria-label={`Evidence cited by ${words.title}`}>
            {events.map((event) => (
              <EventItem key={event.eventId} event={event} />
            ))}
          </ol>
        ) : null}
        {gone > 0 ? (
          <p className="mt-2 text-xs text-fg-subtle">
            {gone === 1 ? 'One cited event is' : `${String(gone)} cited events are`} no longer
            stored (retention or deletion); the hypothesis keeps what it needs to stay readable.
          </p>
        ) : null}
      </details>
    </li>
  )
}

interface TraceContextProps {
  readonly incident: IncidentDetail
  readonly findings: ReadonlyMap<string, FindingRecord>
}

function TraceContext({ incident, findings }: TraceContextProps) {
  const evidenceNote = (findingIds: readonly string[]) => {
    if (findingIds.length === 0) {
      return undefined
    }
    const titles = findingIds.map((findingId) => findings.get(findingId)?.title ?? 'a finding')
    return `Evidence of ${joinWords(titles)}`
  }
  return (
    <Panel
      title="Trace context"
      description="Stored events of the traces that the evidence belongs to, from one correlation window before the incident to one after it, including events that no rule matched."
    >
      {incident.traceIds.length === 0 ? (
        <p className="text-sm text-fg-muted">
          The evidence carries no W3C trace context, so no related events are shown. Devices that
          send a <code>correlation.trace_id</code> with their events get their related events shown
          here, and their findings correlated across devices.
        </p>
      ) : (
        <div className="space-y-3">
          <p className="text-xs text-fg-subtle">
            {incident.traceIds.length === 1 ? 'Trace' : 'Traces'}{' '}
            {incident.traceIds.map((traceId, index) => (
              <span key={traceId}>
                {index === 0 ? '' : ', '}
                <code className="font-mono">{traceId}</code>
              </span>
            ))}
            .
          </p>
          {incident.traceEvents.length === 0 ? (
            <p className="text-sm text-fg-muted">
              No events of these traces are stored for this time.
            </p>
          ) : (
            <ol className="space-y-3" aria-label="Trace events">
              {incident.traceEvents.map((event) => (
                <EventItem
                  key={event.eventId}
                  event={event}
                  note={evidenceNote(event.findingIds)}
                />
              ))}
            </ol>
          )}
        </div>
      )}
    </Panel>
  )
}
