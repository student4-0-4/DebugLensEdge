import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

interface EmptyStateProps {
  readonly icon: LucideIcon
  readonly title: string
  readonly children: ReactNode
}

/**
 * Explains why there is nothing to show. Used for capabilities that are not
 * implemented yet: it must say so plainly and never imply that data exists.
 */
export function EmptyState({ icon: Icon, title, children }: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center rounded-xl border border-dashed border-line-strong bg-surface/60 px-6 py-14 text-center">
      <div className="flex size-12 items-center justify-center rounded-full border border-line-strong bg-surface-raised text-fg-muted">
        <Icon aria-hidden="true" className="size-6" />
      </div>
      <h2 className="mt-4 text-base font-semibold text-fg">{title}</h2>
      <div className="mt-2 max-w-xl space-y-2 text-sm leading-6 text-fg-muted">{children}</div>
    </div>
  )
}
