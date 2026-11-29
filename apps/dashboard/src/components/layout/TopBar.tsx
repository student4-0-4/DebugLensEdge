import { ChevronRight, Menu } from 'lucide-react'
import type { RefObject } from 'react'
import { useLocation } from 'react-router'

import { findNavigationEntry } from '../../app/navigation'
import { ApiStatusIndicator } from '../../features/api-health/ApiStatusIndicator'
import { OperatorStatus } from '../../features/operator-session/OperatorStatus'
import { Brand } from './Brand'
import { MOBILE_NAVIGATION_ID } from './Sidebar'

interface TopBarProps {
  readonly navigationOpen: boolean
  readonly onToggleNavigation: () => void
  readonly menuButtonRef: RefObject<HTMLButtonElement | null>
}

/** Top bar: navigation toggle (small screens), location, operator, and API status. */
export function TopBar({ navigationOpen, onToggleNavigation, menuButtonRef }: TopBarProps) {
  const { pathname } = useLocation()
  const current = findNavigationEntry(pathname)

  return (
    <header className="sticky top-0 z-30 flex h-16 shrink-0 items-center gap-3 border-b border-line bg-canvas/85 px-4 backdrop-blur sm:px-6 lg:px-10">
      <button
        ref={menuButtonRef}
        type="button"
        aria-label="Open navigation"
        aria-expanded={navigationOpen}
        aria-controls={MOBILE_NAVIGATION_ID}
        onClick={onToggleNavigation}
        className="-ml-1 rounded-md p-1.5 text-fg-muted hover:bg-surface-raised hover:text-fg lg:hidden"
      >
        <Menu aria-hidden="true" className="size-5" />
      </button>
      <div className="lg:hidden">
        <Brand compact />
      </div>
      {current ? (
        <p className="hidden items-center gap-1.5 text-sm text-fg-subtle lg:flex">
          {current.section.title}
          <ChevronRight aria-hidden="true" className="size-3.5" />
          <span className="text-fg-muted">{current.item.label}</span>
        </p>
      ) : null}
      <div className="ml-auto flex items-center gap-3">
        <OperatorStatus />
        <ApiStatusIndicator />
      </div>
    </header>
  )
}
