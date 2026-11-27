import type {
  ConditionScalar,
  HypothesisRuleInfo,
  RuleCondition,
  RuleInfo,
  RuleOperator,
} from '../operator-session/types'

const ATTRIBUTE_PREFIX = 'attributes.'

const FIELD_LABELS: Readonly<Record<string, string>> = {
  kind: 'kind',
  name: 'event name',
  severity: 'severity',
  device_id: 'device',
  component: 'component',
  metric: 'metric',
  value: 'value',
  unit: 'unit',
  message: 'message',
  logger: 'logger',
  exception_type: 'exception type',
  category: 'category',
  action: 'action',
  outcome: 'outcome',
  actor: 'actor',
  target: 'target',
}

const OPERATOR_PHRASES: Readonly<Record<RuleOperator, string>> = {
  equals: 'is',
  one_of: 'is one of',
  none_of: 'is none of',
  contains: 'contains',
  starts_with: 'starts with',
  above: 'is above',
  at_least: 'is at least',
  below: 'is below',
  at_most: 'is at most',
}

/** The name of a rule field for people: `attributes.wifi.rssi` becomes `attribute wifi.rssi`. */
export function describeField(field: string): string {
  if (field.startsWith(ATTRIBUTE_PREFIX)) {
    return `attribute ${field.slice(ATTRIBUTE_PREFIX.length)}`
  }
  return FIELD_LABELS[field] ?? field
}

function describeValue(value: ConditionScalar): string {
  return typeof value === 'string' ? `"${value}"` : String(value)
}

function isList(value: RuleCondition['value']): value is readonly ConditionScalar[] {
  return Array.isArray(value)
}

/** One condition as a phrase, such as `action is one of "login", "sudo"`. */
export function describeCondition(condition: RuleCondition): string {
  const value = isList(condition.value)
    ? condition.value.map(describeValue).join(', ')
    : describeValue(condition.value)
  return `${describeField(condition.field)} ${OPERATOR_PHRASES[condition.operator]} ${value}`
}

/** A whole number of seconds in the largest unit that divides it: `300` is `5 minutes`. */
export function formatDuration(seconds: number): string {
  const units: readonly (readonly [number, string])[] = [
    [86_400, 'day'],
    [3_600, 'hour'],
    [60, 'minute'],
    [1, 'second'],
  ]
  for (const [size, unit] of units) {
    if (seconds % size === 0) {
      const count = seconds / size
      return `${String(count)} ${unit}${count === 1 ? '' : 's'}`
    }
  }
  return `${String(seconds)} seconds`
}

/** When a rule creates a finding, in words. */
export function describeTrigger(rule: Pick<RuleInfo, 'threshold' | 'windowSeconds'>): string {
  const window = formatDuration(rule.windowSeconds)
  if (rule.threshold === 1) {
    return `Every matching event. Matches at most ${window} apart are grouped into one finding.`
  }
  return `At least ${String(rule.threshold)} matching events from one device within ${window}.`
}

/** When a hypothesis rule applies, in words; `cause` and `effect` name the two rules. */
export function describeRelation(
  relation: Pick<HypothesisRuleInfo, 'maxDelaySeconds' | 'sameDevice'> & {
    readonly cause: string
    readonly effect: string
  },
): string {
  const where = relation.sameDevice ? 'on the same device' : 'on any device of the incident'
  return (
    `Applies when a finding of "${relation.effect}" starts ${where} at most ` +
    `${formatDuration(relation.maxDelaySeconds)} after a finding of "${relation.cause}" was last seen, ` +
    `and not before it started.`
  )
}
