import { Eye } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'

import { Button } from '../../components/ui/Button'
import { LoadingState } from '../../components/ui/LoadingState'
import { Panel } from '../../components/ui/Panel'
import { StatusBadge } from '../../components/ui/StatusBadge'
import { formatBytes } from '../../lib/download'
import { formatDateTime } from '../../lib/format'
import { describeHypothesis } from '../incidents/describeHypothesis'
import { countOf } from '../incidents/describeIncident'
import { mayDo, useOperatorSession } from '../operator-session/operatorSessionContext'
import {
  AI_PROVIDER_PATH,
  analysisPath,
  analysisRequestPath,
  getJson,
  incidentAnalysesPath,
  parseAiProvider,
  parseAnalysis,
  parseAnalysisDetail,
  parseAnalysisList,
  parseAnalysisPreview,
  postJson,
} from '../operator-session/queryClient'
import type {
  AiProviderInfo,
  AnalysisDetail,
  AnalysisRecord,
  AnalysisRequestPreview,
  CitedEvent,
  CitedFinding,
  FindingRecord,
  IncidentDetail,
} from '../operator-session/types'
import { useOperatorRequest } from '../operator-session/useOperatorRequest'
import {
  briefWords,
  describesEarlierState,
  destinationWords,
  eventCitation,
  findingCitation,
  isWaiting,
  providerName,
  rejectionWords,
  STATUS_LABELS,
  STATUS_TONES,
} from './describeAnalysis'

/** How often the analyses are reloaded while one has not ended. */
export const POLL_MILLISECONDS = 2000

interface AiAnalysisPanelProps {
  readonly incident: IncidentDetail
  readonly findings: ReadonlyMap<string, FindingRecord>
}

/**
 * Optional AI analysis of an incident (ADR-015): review exactly what would be
 * sent, request an analysis, and read the analyses, labeled as AI-generated.
 */
export function AiAnalysisPanel({ incident, findings }: AiAnalysisPanelProps) {
  const { session } = useOperatorSession()
  const provider = useOperatorRequest(AI_PROVIDER_PATH, parseAiProvider)
  const { analyses, failure, reload } = useAnalyses(incident.incidentId)
  const mayRequest = mayDo(session, 'request_ai_analyses')

  return (
    <Panel
      title="AI analysis"
      description="A language model's summary of this incident and its ranking of the hypotheses above, requested by an operator. It can be wrong: check each statement against the evidence it cites. Nothing is changed on devices."
      actions={<StatusBadge tone="info">AI-generated · advisory</StatusBadge>}
    >
      <div className="space-y-5">
        {provider.status === 'loading' ? (
          <LoadingState label="Loading the AI analysis settings…" />
        ) : null}
        {provider.status === 'failed' ? (
          <p className="text-sm text-fg-muted">
            Whether AI analysis is on could not be loaded. {provider.reason}
          </p>
        ) : null}
        {provider.status === 'ready' && !provider.data.enabled ? <AnalysisOff /> : null}
        {provider.status === 'ready' && provider.data.enabled && mayRequest ? (
          <RequestAnalysis
            incidentId={incident.incidentId}
            provider={provider.data}
            onRequested={reload}
          />
        ) : null}
        {provider.status === 'ready' && provider.data.enabled && !mayRequest ? (
          <p className="text-sm text-fg-muted">
            Your role, {session?.role}, can read the analyses of this incident but not request new
            ones, because a request sends a brief of the incident to the AI provider. Operators with
            the responder or admin role can request them. An administrator changes roles on the API
            host with <code className="font-mono">debuglens-api operators set-role</code>.
          </p>
        ) : null}
        <AnalysisList
          analyses={analyses}
          failure={failure}
          incident={incident}
          findings={findings}
          showEmpty={provider.status === 'ready' && provider.data.enabled}
        />
      </div>
    </Panel>
  )
}

function AnalysisOff() {
  return (
    <p className="text-sm text-fg-muted">
      AI analysis is off. It is optional and never required: the hypotheses above come from
      DebugLens itself. To turn it on, an administrator sets{' '}
      <code className="font-mono">DEBUGLENS_API_AI_PROVIDER</code> on the API host:{' '}
      <code className="font-mono">ollama</code> for a model you run, or{' '}
      <code className="font-mono">anthropic</code> for Claude, a remote service.
    </p>
  )
}

interface AnalysesState {
  readonly incidentId: string
  readonly analyses: readonly AnalysisRecord[] | null
  readonly failure: string | null
}

/** The incident's analyses, reloaded while one of them has not ended. */
function useAnalyses(incidentId: string) {
  const { session, fetchFn, expire } = useOperatorSession()
  const token = session?.token ?? null
  const [state, setState] = useState<AnalysesState>({
    incidentId,
    analyses: null,
    failure: null,
  })
  const [reloads, setReloads] = useState(0)
  const reload = useCallback(() => {
    setReloads((count) => count + 1)
  }, [])

  useEffect(() => {
    if (token === null) {
      return
    }
    const controller = new AbortController()
    let active = true
    void getJson(incidentAnalysesPath(incidentId), parseAnalysisList, {
      token,
      fetchFn,
      signal: controller.signal,
    }).then((outcome) => {
      if (!active || outcome.kind === 'aborted') {
        return
      }
      if (outcome.kind === 'unauthorized') {
        expire()
        return
      }
      setState((previous) => {
        const known = previous.incidentId === incidentId ? previous.analyses : null
        return outcome.kind === 'ok'
          ? { incidentId, analyses: outcome.data, failure: null }
          : { incidentId, analyses: known, failure: outcome.reason }
      })
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [incidentId, token, fetchFn, expire, reloads])

  const current = state.incidentId === incidentId ? state : null
  const waiting = current?.analyses?.some(isWaiting) ?? false
  useEffect(() => {
    if (!waiting) {
      return
    }
    const timer = window.setTimeout(reload, POLL_MILLISECONDS)
    return () => {
      window.clearTimeout(timer)
    }
  }, [waiting, reload, state])

  return { analyses: current?.analyses ?? null, failure: current?.failure ?? null, reload }
}

type Review =
  | { readonly status: 'idle' }
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly preview: AnalysisRequestPreview }
  | { readonly status: 'sending'; readonly preview: AnalysisRequestPreview }
  | { readonly status: 'failed'; readonly reason: string }

interface RequestAnalysisProps {
  readonly incidentId: string
  readonly provider: AiProviderInfo
  readonly onRequested: () => void
}

function RequestAnalysis({ incidentId, provider, onRequested }: RequestAnalysisProps) {
  const { session, fetchFn, expire, refresh } = useOperatorSession()
  const [review, setReview] = useState<Review>({ status: 'idle' })
  const [notice, setNotice] = useState<string | null>(null)
  const name = providerName(provider.provider ?? '')

  const loadPreview = async (reason: string | null) => {
    if (session === null) {
      return
    }
    setReview({ status: 'loading' })
    setNotice(reason)
    const result = await getJson(analysisRequestPath(incidentId), parseAnalysisPreview, {
      token: session.token,
      fetchFn,
    })
    if (result.kind === 'ok') {
      setReview({ status: 'ready', preview: result.data })
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setReview({ status: 'failed', reason: `The request could not be prepared. ${result.reason}` })
      if (result.forbidden === true) {
        void refresh() // the role changed since sign-in
      }
    } else {
      setReview({ status: 'idle' })
    }
  }

  const send = async (preview: AnalysisRequestPreview) => {
    if (session === null) {
      return
    }
    setReview({ status: 'sending', preview })
    setNotice(null)
    const result = await postJson(
      incidentAnalysesPath(incidentId),
      { request_sha256: preview.sha256 },
      parseAnalysis,
      { token: session.token, fetchFn },
    )
    if (result.kind === 'ok') {
      setReview({ status: 'idle' })
      setNotice(
        `The analysis was requested from ${name}. It runs in the background; this page shows it when it ends.`,
      )
      onRequested()
    } else if (result.kind === 'refused' && result.reason === 'request_changed') {
      await loadPreview(
        'The incident changed since you reviewed the request, so nothing was sent. Review the new request below.',
      )
    } else if (result.kind === 'refused') {
      setReview({ status: 'idle' })
      setNotice(result.detail ?? `The API refused the request (HTTP ${String(result.status)}).`)
      onRequested()
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setReview({
        status: 'failed',
        reason: `The analysis could not be requested. ${result.reason}`,
      })
      if (result.forbidden === true) {
        void refresh() // the role changed since sign-in
      }
    } else {
      setReview({ status: 'idle' })
    }
  }

  return (
    <div className="space-y-3">
      <p className="text-sm text-fg">
        {destinationWords({
          provider: provider.provider ?? '',
          location: provider.location,
          model: provider.model ?? '',
          url: provider.url ?? '',
        })}
      </p>
      {notice === null ? null : (
        <p role="status" className="text-sm text-fg-muted">
          {notice}
        </p>
      )}
      {review.status === 'idle' || review.status === 'failed' ? (
        <Button
          onClick={() => {
            void loadPreview(null)
          }}
        >
          <Eye aria-hidden="true" className="size-4" />
          Review what would be sent
        </Button>
      ) : null}
      {review.status === 'failed' ? (
        <p role="alert" className="text-sm text-critical">
          {review.reason}
        </p>
      ) : null}
      {review.status === 'loading' ? <LoadingState label="Preparing the request…" /> : null}
      {review.status === 'ready' || review.status === 'sending' ? (
        <RequestReview
          preview={review.preview}
          sending={review.status === 'sending'}
          onSend={(preview) => {
            void send(preview)
          }}
          onCancel={() => {
            setReview({ status: 'idle' })
          }}
        />
      ) : null}
    </div>
  )
}

interface RequestReviewProps {
  readonly preview: AnalysisRequestPreview
  readonly sending: boolean
  readonly onSend: (preview: AnalysisRequestPreview) => void
  readonly onCancel: () => void
}

function RequestReview({ preview, sending, onSend, onCancel }: RequestReviewProps) {
  const name = providerName(preview.provider)
  return (
    <section
      aria-label="Request to review"
      className="space-y-3 rounded-lg border border-line bg-surface-raised/40 p-4"
    >
      <p className="text-sm text-fg">
        The request holds a brief of {briefWords(preview.counts)} ({formatBytes(preview.bytes)}).
        Its SHA-256 digest is <code className="font-mono break-all">{preview.sha256}</code>.
      </p>
      {preview.location === 'remote' ? (
        <p className="text-sm text-warning">
          Sending it gives {name} a redacted copy of this incident&apos;s event content. Send it
          only if the incident&apos;s data may leave this installation.
        </p>
      ) : null}
      <details>
        <summary className="cursor-pointer text-xs text-accent">The brief</summary>
        <pre className="mt-2 max-h-96 overflow-auto rounded-md bg-canvas p-3 text-xs text-fg-muted">
          {JSON.stringify(preview.brief, null, 2)}
        </pre>
      </details>
      <details>
        <summary className="cursor-pointer text-xs text-accent">The exact request</summary>
        <p className="mt-2 text-xs text-fg-subtle">
          POST <span className="font-mono">{preview.url}</span>
        </p>
        <pre className="mt-2 max-h-96 overflow-auto rounded-md bg-canvas p-3 text-xs text-fg-muted">
          {JSON.stringify(preview.body, null, 2)}
        </pre>
      </details>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          disabled={sending}
          onClick={() => {
            onSend(preview)
          }}
        >
          {sending ? 'Sending…' : `Send to ${name}`}
        </Button>
        <Button disabled={sending} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </section>
  )
}

interface AnalysisListProps {
  readonly analyses: readonly AnalysisRecord[] | null
  readonly failure: string | null
  readonly incident: IncidentDetail
  readonly findings: ReadonlyMap<string, FindingRecord>
  readonly showEmpty: boolean
}

function AnalysisList({ analyses, failure, incident, findings, showEmpty }: AnalysisListProps) {
  return (
    <>
      {failure === null ? null : (
        <p className="text-sm text-fg-muted">The analyses could not be loaded. {failure}</p>
      )}
      {analyses !== null && analyses.length === 0 && showEmpty ? (
        <p className="text-sm text-fg-muted">No analysis of this incident has been requested.</p>
      ) : null}
      {analyses !== null && analyses.length > 0 ? (
        <ol className="space-y-3" aria-label="AI analyses">
          {analyses.map((analysis) => (
            <AnalysisItem
              key={analysis.analysisId}
              analysis={analysis}
              incident={incident}
              findings={findings}
            />
          ))}
        </ol>
      ) : null}
    </>
  )
}

interface AnalysisItemProps {
  readonly analysis: AnalysisRecord
  readonly incident: IncidentDetail
  readonly findings: ReadonlyMap<string, FindingRecord>
}

function AnalysisItem({ analysis, incident, findings }: AnalysisItemProps) {
  const cited = {
    findings: new Map(analysis.citedFindings.map((finding) => [finding.findingId, finding])),
    events: new Map(analysis.citedEvents.map((event) => [event.eventId, event])),
  }
  const answeredBy =
    analysis.answeredBy !== null && analysis.answeredBy !== analysis.model
      ? `; answered by ${analysis.answeredBy}`
      : ''
  return (
    <li className="space-y-3 rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={STATUS_TONES[analysis.status]} pulse={isWaiting(analysis)}>
          {STATUS_LABELS[analysis.status]}
        </StatusBadge>
        <span className="text-sm font-semibold text-fg">
          {providerName(analysis.provider)} · <span className="font-mono">{analysis.model}</span>
        </span>
        <time dateTime={analysis.requestedAt} className="ml-auto text-xs text-fg-muted">
          {formatDateTime(analysis.requestedAt)}
        </time>
      </div>
      <p className="text-xs text-fg-subtle">
        Requested by {analysis.requestedBy}
        {analysis.location === 'remote' ? ' from a remote provider' : ' from a local model'}
        {answeredBy}.
      </p>
      {describesEarlierState(analysis, incident.updatedAt) ? (
        <p className="text-xs text-warning">
          The incident changed after this analysis was requested: it describes an earlier state.
        </p>
      ) : null}
      {isWaiting(analysis) ? (
        <p className="text-sm text-fg-muted">
          {analysis.status === 'pending'
            ? 'Waiting to be sent to the provider.'
            : 'Sent to the provider; waiting for its answer.'}
        </p>
      ) : null}
      {analysis.status === 'failed' && analysis.error !== null ? (
        <p className="text-sm text-critical">{analysis.error}</p>
      ) : null}
      {analysis.summary.length > 0 ? (
        <div>
          <h3 className="text-xs font-semibold tracking-wide text-fg-muted uppercase">Summary</h3>
          <ol className="mt-2 space-y-2" aria-label="Summary by the AI model">
            {analysis.summary.map((statement, index) => (
              <li key={index} className="text-sm text-fg">
                <p className="whitespace-pre-line">{statement.text}</p>
                <Citations
                  findingIds={statement.findingIds}
                  eventIds={statement.eventIds}
                  cited={cited}
                />
              </li>
            ))}
          </ol>
        </div>
      ) : null}
      {analysis.ranking.length > 0 ? (
        <div>
          <h3 className="text-xs font-semibold tracking-wide text-fg-muted uppercase">
            Ranking of the hypotheses
          </h3>
          <ol className="mt-2 space-y-2" aria-label="Hypotheses ranked by the AI model">
            {analysis.ranking.map((ranked) => (
              <li key={ranked.rank} className="text-sm text-fg">
                <p className="font-medium">
                  {String(ranked.rank)}. {describeHypothesis(ranked.hypothesis, findings).title}
                </p>
                <p className="whitespace-pre-line text-fg-muted">{ranked.reason}</p>
                <Citations
                  findingIds={ranked.findingIds}
                  eventIds={ranked.eventIds}
                  cited={cited}
                />
              </li>
            ))}
          </ol>
        </div>
      ) : null}
      {analysis.rejected.length > 0 ? (
        <details>
          <summary className="cursor-pointer text-xs text-accent">
            {countOf(analysis.rejected.length, 'part')} of the answer left out by the checks
          </summary>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-fg-muted">
            {analysis.rejected.map((rejection, index) => (
              <li key={index}>{rejectionWords(rejection)}</li>
            ))}
          </ul>
        </details>
      ) : null}
      <RequestRecord analysis={analysis} />
    </li>
  )
}

interface CitationsProps {
  readonly findingIds: readonly string[]
  readonly eventIds: readonly string[]
  readonly cited: {
    readonly findings: ReadonlyMap<string, CitedFinding>
    readonly events: ReadonlyMap<string, CitedEvent>
  }
}

function Citations({ findingIds, eventIds, cited }: CitationsProps) {
  const items = [
    ...findingIds.map((findingId) => {
      const finding = cited.findings.get(findingId)
      return {
        key: findingId,
        words: `Finding: ${finding === undefined ? findingId : findingCitation(finding)}`,
      }
    }),
    ...eventIds.map((eventId) => {
      const event = cited.events.get(eventId)
      return {
        key: eventId,
        words: `Event: ${event === undefined ? eventId : eventCitation(event)}`,
      }
    }),
  ]
  return (
    <ul className="mt-1 flex flex-wrap gap-1.5" aria-label="Cited evidence">
      {items.map((item) => (
        <li
          key={item.key}
          className="rounded-md border border-line bg-surface px-2 py-0.5 text-xs text-fg-muted"
        >
          {item.words}
        </li>
      ))}
    </ul>
  )
}

type RecordState =
  | { readonly status: 'closed' }
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly detail: AnalysisDetail }
  | { readonly status: 'failed'; readonly reason: string }

/** The exact request that was sent and the raw answer, loaded when opened. */
function RequestRecord({ analysis }: { readonly analysis: AnalysisRecord }) {
  const { session, fetchFn, expire } = useOperatorSession()
  const [record, setRecord] = useState<RecordState>({ status: 'closed' })

  const load = async () => {
    if (session === null || record.status !== 'closed') {
      return
    }
    setRecord({ status: 'loading' })
    const result = await getJson(analysisPath(analysis.analysisId), parseAnalysisDetail, {
      token: session.token,
      fetchFn,
    })
    if (result.kind === 'ok') {
      setRecord({ status: 'ready', detail: result.data })
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setRecord({ status: 'failed', reason: result.reason })
    } else {
      setRecord({ status: 'closed' })
    }
  }

  return (
    <details
      onToggle={(event) => {
        if (event.currentTarget.open) {
          void load()
        }
      }}
    >
      <summary className="cursor-pointer text-xs text-accent">
        The request that was sent ({formatBytes(analysis.requestBytes)}) and the raw answer
      </summary>
      {record.status === 'loading' ? <LoadingState label="Loading the request…" /> : null}
      {record.status === 'failed' ? (
        <p className="mt-2 text-xs text-critical">
          The request could not be loaded. {record.reason}
        </p>
      ) : null}
      {record.status === 'ready' ? (
        <div className="mt-2 space-y-2">
          <p className="text-xs text-fg-subtle">
            POST <span className="font-mono">{record.detail.request.url}</span>, SHA-256{' '}
            <code className="font-mono break-all">{record.detail.requestSha256}</code>
          </p>
          <pre className="max-h-96 overflow-auto rounded-md bg-canvas p-3 text-xs text-fg-muted">
            {JSON.stringify(record.detail.request.body, null, 2)}
          </pre>
          <p className="text-xs text-fg-subtle">The raw answer, before the checks:</p>
          <pre className="max-h-96 overflow-auto rounded-md bg-canvas p-3 text-xs whitespace-pre-wrap text-fg-muted">
            {record.detail.output ?? 'No answer was received.'}
          </pre>
        </div>
      ) : null}
    </details>
  )
}
