import type { StatusTone } from '../../components/ui/StatusBadge'
import type { AuditAction, AuditEntryRecord } from '../operator-session/types'

/** What each action of the audit log records, in words (ADR-016). */
export const ACTION_WORDS: Readonly<Record<AuditAction, string>> = {
  'device.register': 'Device registration',
  'device.rotate_token': 'Device token rotation',
  'device.revoke': 'Device revocation',
  'device.delete': 'Device deletion',
  'operator.register': 'Operator registration',
  'operator.rotate_token': 'Operator token rotation',
  'operator.revoke': 'Operator revocation',
  'operator.set_role': 'Role change',
  'capsule.export': 'Capsule export',
  'ai_analysis.review': 'AI analysis review',
  'ai_analysis.request': 'AI analysis request',
  'audit_log.read': 'Audit log read',
  'retention.delete_events': 'Expired events deleted',
  'retention.delete_audit_entries': 'Expired audit entries deleted',
}

function isKnownAction(action: string): action is AuditAction {
  return Object.hasOwn(ACTION_WORDS, action)
}

/** The action in words; actions this dashboard does not know are shown by their code. */
export function actionWords(action: string): string {
  return isKnownAction(action) ? ACTION_WORDS[action] : action
}

const ACTOR_KINDS: Readonly<Record<string, string>> = {
  operator: 'operator',
  host: 'API host account',
  system: 'DebugLens',
}

/** Who acted: the name, and what kind of actor it is. */
export function actorWords(entry: AuditEntryRecord): string {
  return `${entry.actorName} (${ACTOR_KINDS[entry.actorKind] ?? entry.actorKind})`
}

const TARGET_KINDS: Readonly<Record<string, string>> = {
  device: 'Device',
  operator: 'Operator',
  incident: 'Incident',
  events: 'Stored events',
  audit_log: 'Audit log',
}

/** What the action was about, or null for nothing in particular. */
export function targetWords(entry: AuditEntryRecord): string | null {
  if (entry.targetKind === null) {
    return null
  }
  const kind = TARGET_KINDS[entry.targetKind] ?? entry.targetKind
  return entry.targetId === null ? kind : `${kind} ${entry.targetId}`
}

/** The outcome as a status label: text first, color second. */
export function outcomePresentation(outcome: string): {
  readonly label: string
  readonly tone: StatusTone
} {
  if (outcome === 'succeeded') {
    return { label: 'Succeeded', tone: 'success' }
  }
  if (outcome === 'denied') {
    return { label: 'Denied by role', tone: 'warning' }
  }
  return { label: outcome, tone: 'neutral' }
}

/** The details as `key: value` pairs, sorted by key. */
export function detailPairs(
  details: AuditEntryRecord['details'],
): readonly (readonly [string, string])[] {
  return Object.keys(details)
    .sort()
    .map((key) => {
      const value = details[key]
      const text = typeof value === 'boolean' ? (value ? 'yes' : 'no') : String(value)
      return [key.replaceAll('_', ' '), text] as const
    })
}
