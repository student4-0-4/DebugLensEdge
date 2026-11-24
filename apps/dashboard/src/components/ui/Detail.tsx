import { cx } from '../../lib/cx'

interface DetailProps {
  readonly term: string
  readonly value: string
  /** Render the value in the monospace font (identifiers, versions, URLs). */
  readonly mono?: boolean | undefined
}

/** One term/value pair; render inside a `<dl>`. */
export function Detail({ term, value, mono = false }: DetailProps) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-medium tracking-wider text-fg-subtle uppercase">{term}</dt>
      <dd className={cx('mt-1 text-sm break-words text-fg', mono && 'font-mono')}>{value}</dd>
    </div>
  )
}
