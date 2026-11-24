import { useId, type ReactNode } from 'react'

import { cx } from '../../lib/cx'

interface PanelProps {
  readonly title: string
  readonly description?: string | undefined
  /** Rendered at the right of the panel header, for example a status badge. */
  readonly actions?: ReactNode
  readonly children: ReactNode
  readonly className?: string | undefined
}

/** A titled content section; its heading labels the region for assistive tech. */
export function Panel({ title, description, actions, children, className }: PanelProps) {
  const headingId = useId()
  return (
    <section
      aria-labelledby={headingId}
      className={cx('rounded-xl border border-line bg-surface shadow-panel', className)}
    >
      <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div className="min-w-0">
          <h2 id={headingId} className="text-sm font-semibold text-fg">
            {title}
          </h2>
          {description ? <p className="mt-1 text-sm text-fg-muted">{description}</p> : null}
        </div>
        {actions ? <div className="shrink-0">{actions}</div> : null}
      </header>
      <div className="px-5 py-5">{children}</div>
    </section>
  )
}
