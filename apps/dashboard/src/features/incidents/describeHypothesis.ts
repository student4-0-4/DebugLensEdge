import type { FindingRecord, HypothesisBasis, HypothesisRecord } from '../operator-session/types'

/** What each basis of a hypothesis is called, from the strongest to the weakest (ADR-013). */
export const BASIS_LABELS: Readonly<Record<HypothesisBasis, string>> = {
  declared: 'Declared relation',
  trace: 'Trace order',
  time: 'Time order',
}

/** Why a hypothesis of each basis was proposed, and how much it rests on. */
export const BASIS_EXPLANATIONS: Readonly<Record<HypothesisBasis, string>> = {
  declared:
    'A hypothesis rule in the rule files says that findings of the first rule can cause findings of the second, and they occurred in that order.',
  trace:
    'Events of one trace belong to one operation, so its first warning or worse is a likely place to start looking.',
  time: 'Only the order in time suggests this: a starting point for an investigation, not a conclusion.',
}

function plural(count: number, unit: string): string {
  return `${String(count)} ${unit}${count === 1 ? '' : 's'}`
}

/** A delay in words, rounded to its largest sensible unit: `45 seconds`, `12 minutes`, `3 hours`. */
export function formatDelay(milliseconds: number): string {
  const seconds = Math.max(0, Math.round(milliseconds / 1000))
  if (seconds < 90) {
    return plural(seconds, 'second')
  }
  const minutes = Math.round(seconds / 60)
  if (minutes < 90) {
    return plural(minutes, 'minute')
  }
  const hours = Math.round(minutes / 60)
  if (hours < 48) {
    return plural(hours, 'hour')
  }
  return plural(Math.round(hours / 24), 'day')
}

/** `A`, `A and B`, `A, B, and C`. */
export function joinWords(words: readonly string[]): string {
  if (words.length <= 2) {
    return words.join(' and ')
  }
  return `${words.slice(0, -1).join(', ')}, and ${String(words.at(-1))}`
}

/** A trace id shortened for reading: its first 8 hex digits. */
export function shortTraceId(traceId: string): string {
  return `${traceId.slice(0, 8)}…`
}

export interface HypothesisWords {
  /** A short headline. */
  readonly title: string
  /** What the hypothesis says, in one sentence. */
  readonly statement: string
  /** When the cause occurred (ISO 8601), if known. */
  readonly causeAt: string | null
}

function findingWords(finding: FindingRecord): string {
  return `${finding.title} on ${finding.deviceId}`
}

/**
 * A hypothesis in words, naming its cause and the findings it may explain.
 *
 * @param findings - The incident's findings by id; a finding that is not
 *   among them (an incident lists at most 200) is called "another finding".
 */
export function describeHypothesis(
  hypothesis: HypothesisRecord,
  findings: ReadonlyMap<string, FindingRecord>,
): HypothesisWords {
  const causeFinding =
    hypothesis.causeFindingId === null ? undefined : findings.get(hypothesis.causeFindingId)
  const causeAt = hypothesis.causeEvent?.occurredAt ?? causeFinding?.firstSeenAt ?? null
  const effects = hypothesis.effectFindingIds.map((findingId) => {
    const effect = findings.get(findingId)
    if (effect === undefined) {
      return 'another finding'
    }
    if (causeAt === null) {
      return findingWords(effect)
    }
    const delay = Date.parse(effect.firstSeenAt) - Date.parse(causeAt)
    const when = delay <= 0 ? 'at the same time' : `${formatDelay(delay)} later`
    return `${findingWords(effect)} ${when}`
  })
  const then = effects.length === 0 ? '' : `; then ${joinWords(effects)}`

  if (hypothesis.basis === 'trace') {
    const event = hypothesis.causeEvent
    const trace =
      hypothesis.traceId === null ? 'its trace' : `trace ${shortTraceId(hypothesis.traceId)}`
    const first = event === null ? 'An event' : `${event.name} on ${event.deviceId}`
    const evidence = causeFinding === undefined ? '' : `, evidence of ${causeFinding.title},`
    return {
      title: `First warning or worse in ${trace}`,
      statement: `${first}${evidence} was the first event of severity warning or higher in ${trace}${then}.`,
      causeAt,
    }
  }
  const cause =
    causeFinding === undefined
      ? hypothesis.causeEvent === null
        ? 'A finding'
        : `${hypothesis.causeEvent.name} on ${hypothesis.causeEvent.deviceId}`
      : findingWords(causeFinding)
  const statement = `${cause} came first${then}.`
  if (hypothesis.basis === 'declared') {
    return { title: hypothesis.relation?.title ?? 'Declared relation', statement, causeAt }
  }
  return {
    title: `${causeFinding?.title ?? 'A finding'} started first`,
    statement,
    causeAt,
  }
}
