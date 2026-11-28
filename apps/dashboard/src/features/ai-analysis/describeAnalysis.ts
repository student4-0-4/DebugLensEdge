import type { StatusTone } from '../../components/ui/StatusBadge'
import { formatDateTime } from '../../lib/format'
import { countOf } from '../incidents/describeIncident'
import { joinWords } from '../incidents/describeHypothesis'
import type {
  AiLocation,
  AnalysisRecord,
  AnalysisRejection,
  AnalysisStatus,
  BriefCounts,
  CitedEvent,
  CitedFinding,
} from '../operator-session/types'

export const STATUS_LABELS: Readonly<Record<AnalysisStatus, string>> = {
  pending: 'Waiting',
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
}

export const STATUS_TONES: Readonly<Record<AnalysisStatus, StatusTone>> = {
  pending: 'neutral',
  running: 'info',
  completed: 'success',
  failed: 'critical',
}

const PROVIDER_NAMES: Readonly<Record<string, string>> = {
  ollama: 'Ollama',
  anthropic: 'Anthropic',
}

/** A provider's name for people, for example "Ollama". */
export function providerName(provider: string): string {
  return PROVIDER_NAMES[provider] ?? provider
}

interface Destination {
  readonly provider: string
  readonly location: AiLocation | null
  readonly model: string
  readonly url: string
}

/** Where an analysis request goes and who receives the brief, in words. */
export function destinationWords({ provider, location, model, url }: Destination): string {
  if (location === 'remote') {
    return `The model ${model} of ${providerName(provider)} at ${url}, a remote service: the brief leaves this installation, and the provider's terms apply to it.`
  }
  return `The model ${model} on the ${providerName(provider)} server at ${url}, which your organization runs: the brief stays on machines you control.`
}

/** Whether an analysis has not ended yet. */
export function isWaiting(analysis: AnalysisRecord): boolean {
  return analysis.status === 'pending' || analysis.status === 'running'
}

/** Whether the incident changed after the analysis was requested. */
export function describesEarlierState(
  analysis: AnalysisRecord,
  incidentUpdatedAt: string,
): boolean {
  return Date.parse(incidentUpdatedAt) > Date.parse(analysis.incidentUpdatedAt)
}

/** What a brief holds, for example "2 findings, 1 hypothesis, and 12 events". */
export function briefWords(counts: BriefCounts): string {
  const held = joinWords([
    countOf(counts.findings, 'finding'),
    countOf(counts.hypotheses, 'hypothesis', 'hypotheses'),
    countOf(counts.events, 'event'),
  ])
  const omitted = [
    counts.omittedFindings > 0 ? countOf(counts.omittedFindings, 'finding') : null,
    counts.omittedEvents > 0 ? countOf(counts.omittedEvents, 'event') : null,
  ].filter((words): words is string => words !== null)
  return omitted.length === 0
    ? held
    : `${held}; ${joinWords(omitted)} left out by the brief's limits`
}

/** A part of the answer that the checks left out, as a sentence. */
export function rejectionWords(rejection: AnalysisRejection): string {
  const part = rejection.part === 'summary' ? 'A statement' : 'A ranked hypothesis'
  return `${part} ${rejection.reason}.`
}

/** A cited finding, for example "Application errors on node-1". */
export function findingCitation(finding: CitedFinding): string {
  return `${finding.title} on ${finding.deviceId}`
}

/** A cited event, for example "app.io_error on node-1 at 27 Nov 2026, 12:00:00". */
export function eventCitation(event: CitedEvent): string {
  const stored = event.stored ? '' : ' (no longer stored)'
  return `${event.name} on ${event.deviceId} at ${formatDateTime(event.occurredAt)}${stored}`
}
