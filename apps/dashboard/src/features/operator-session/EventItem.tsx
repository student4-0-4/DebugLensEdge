import type { ReactNode } from 'react'

import { StatusBadge } from '../../components/ui/StatusBadge'
import { formatDateTime } from '../../lib/format'
import { severityTone } from './eventSummary'
import type { EventRecord } from './types'

interface EventItemProps {
  readonly event: EventRecord
  /** A remark about the event's role, such as which finding it is evidence of. */
  readonly note?: string | undefined
  /** More about the event in its context, such as an anomaly assessment. */
  readonly children?: ReactNode
}

/** One stored event: summary, device, times, and its JSON (rendered as text, never as HTML). */
export function EventItem({ event, note, children }: EventItemProps) {
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={severityTone[event.severity]}>{event.severity}</StatusBadge>
        <span className="font-mono text-sm text-fg">{event.name}</span>
        <span className="text-xs text-fg-subtle">{event.kind}</span>
        <time dateTime={event.occurredAt} className="ml-auto text-xs text-fg-muted">
          {formatDateTime(event.occurredAt)}
        </time>
      </div>
      {note === undefined ? null : <p className="mt-1 text-xs text-accent">{note}</p>}
      <p className="mt-2 text-sm break-words text-fg-muted">{event.summary}</p>
      {children}
      <p className="mt-1 text-xs text-fg-subtle">
        Device <span className="font-mono">{event.deviceId}</span>, received{' '}
        <time dateTime={event.receivedAt}>{formatDateTime(event.receivedAt)}</time>
      </p>
      <details className="mt-2">
        <summary className="cursor-pointer text-xs text-accent">Event JSON</summary>
        <pre className="mt-2 overflow-x-auto rounded-md bg-surface-sunken p-3 font-mono text-xs text-fg-muted">
          {JSON.stringify(event.document, null, 2)}
        </pre>
      </details>
    </li>
  )
}
