import type { StatusTone } from '../../components/ui/StatusBadge'
import type { EventKind, Severity } from './types'

const MAX_SUMMARY_LENGTH = 160

function text(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null
}

function truncate(value: string): string {
  const firstLine = value.split('\n', 1)[0] ?? ''
  return firstLine.length > MAX_SUMMARY_LENGTH
    ? `${firstLine.slice(0, MAX_SUMMARY_LENGTH - 1)}…`
    : firstLine
}

/** One line describing an event's payload, for lists. Rendered as text, never as HTML. */
export function summarizeEvent(
  kind: EventKind,
  payload: Readonly<Record<string, unknown>>,
): string {
  switch (kind) {
    case 'telemetry': {
      const metric = text(payload.metric) ?? 'value'
      const value = typeof payload.value === 'number' ? String(payload.value) : '?'
      const unit = text(payload.unit)
      return unit === null ? `${metric} = ${value}` : `${metric} = ${value} ${unit}`
    }
    case 'log':
      return truncate(text(payload.message) ?? '')
    case 'security': {
      const category = text(payload.category) ?? 'security'
      const action = text(payload.action) ?? 'action'
      const outcome = text(payload.outcome) ?? 'unknown'
      return `${category}: ${action} (${outcome})`
    }
  }
}

/** Badge tone of each severity; the badge always shows the severity as text too. */
export const severityTone: Readonly<Record<Severity, StatusTone>> = {
  debug: 'neutral',
  info: 'info',
  notice: 'info',
  warning: 'warning',
  error: 'critical',
  critical: 'critical',
}
