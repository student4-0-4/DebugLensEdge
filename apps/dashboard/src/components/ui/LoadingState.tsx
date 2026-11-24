import { LoaderCircle } from 'lucide-react'

interface LoadingStateProps {
  readonly label: string
}

/** Inline progress indicator with a visible text label. */
export function LoadingState({ label }: LoadingStateProps) {
  return (
    <div className="flex items-center gap-3 text-sm text-fg-muted">
      <LoaderCircle aria-hidden="true" className="size-4 text-accent motion-safe:animate-spin" />
      <span>{label}</span>
    </div>
  )
}
