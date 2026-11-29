import { useId } from 'react'
import { Link } from 'react-router'

import { cx } from '../../lib/cx'

interface BrandMarkProps {
  readonly className?: string | undefined
}

/** The DebugLens Edge logo mark: a lens over a signal trace. Decorative. */
export function BrandMark({ className }: BrandMarkProps) {
  const gradientId = useId()
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className={cx('shrink-0', className)}>
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#22d3ee" />
          <stop offset="1" stopColor="#3b82f6" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="7" fill="#111a2c" />
      <circle
        cx="14"
        cy="14"
        r="7.5"
        fill="none"
        stroke={`url(#${gradientId})`}
        strokeWidth="2.5"
      />
      <path
        d="M19.6 19.6 25 25"
        stroke={`url(#${gradientId})`}
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <path
        d="M9.5 14h2l1.2-2.5 2 5 1.3-2.5h2.5"
        fill="none"
        stroke="#e6ecf5"
        strokeWidth="1.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

interface BrandProps {
  /** Show only the mark on phones (the top bar); the name stays for assistive technology. */
  readonly compact?: boolean | undefined
}

/** Logo and product name, linking to the overview. */
export function Brand({ compact = false }: BrandProps) {
  return (
    <Link to="/" className="flex items-center gap-3 rounded-lg">
      <BrandMark className="size-8" />
      <span className={cx('leading-tight', compact && 'sr-only sm:not-sr-only')}>
        <span className="block text-sm font-semibold whitespace-nowrap text-fg">
          DebugLens Edge
        </span>
        <span className="block text-[11px] tracking-wider whitespace-nowrap text-fg-subtle uppercase">
          Diagnostics · Security
        </span>
      </span>
    </Link>
  )
}
