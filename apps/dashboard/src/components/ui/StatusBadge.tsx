import type { ReactNode } from 'react'

import { cx } from '../../lib/cx'

export type StatusTone = 'success' | 'warning' | 'critical' | 'info' | 'neutral'

const toneClasses: Record<StatusTone, { readonly badge: string; readonly dot: string }> = {
  success: { badge: 'border-success/30 bg-success/10 text-success', dot: 'bg-success' },
  warning: { badge: 'border-warning/30 bg-warning/10 text-warning', dot: 'bg-warning' },
  critical: { badge: 'border-critical/30 bg-critical/10 text-critical', dot: 'bg-critical' },
  info: { badge: 'border-accent/30 bg-accent/10 text-accent', dot: 'bg-accent' },
  neutral: { badge: 'border-line-strong bg-surface-raised text-fg-muted', dot: 'bg-fg-subtle' },
}

interface StatusBadgeProps {
  readonly tone: StatusTone
  readonly children: ReactNode
  /** Animate the dot to signal an ongoing activity (respects reduced motion). */
  readonly pulse?: boolean | undefined
  readonly className?: string | undefined
}

/** A status label. Meaning is always carried by text, never by color alone. */
export function StatusBadge({ tone, children, pulse = false, className }: StatusBadgeProps) {
  const classes = toneClasses[tone]
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap',
        classes.badge,
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cx('size-1.5 rounded-full', classes.dot, pulse && 'motion-safe:animate-pulse')}
      />
      {children}
    </span>
  )
}
