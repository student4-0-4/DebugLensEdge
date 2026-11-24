import { X } from 'lucide-react'
import { useEffect, useId, useRef } from 'react'
import { NavLink } from 'react-router'

import { navigation, type NavigationSection } from '../../app/navigation'
import { cx } from '../../lib/cx'
import { Brand } from './Brand'

export const MOBILE_NAVIGATION_ID = 'mobile-navigation'

interface NavigationGroupProps {
  readonly section: NavigationSection
  readonly onNavigate?: (() => void) | undefined
}

function NavigationGroup({ section, onNavigate }: NavigationGroupProps) {
  const labelId = useId()
  return (
    <div className="mb-6 last:mb-0">
      <p
        id={labelId}
        className="px-3 text-[11px] font-semibold tracking-wider text-fg-subtle uppercase"
      >
        {section.title}
      </p>
      <ul aria-labelledby={labelId} className="mt-2 space-y-1">
        {section.items.map((item) => (
          <li key={item.to}>
            <NavLink
              to={item.to}
              end={item.end}
              onClick={onNavigate}
              className={({ isActive }) =>
                cx(
                  'group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors',
                  isActive
                    ? 'bg-accent/10 text-fg shadow-[inset_2px_0_0_0_var(--color-accent)]'
                    : 'text-fg-muted hover:bg-surface-raised hover:text-fg',
                )
              }
            >
              {({ isActive }) => (
                <>
                  <item.icon
                    aria-hidden="true"
                    className={cx(
                      'size-4 shrink-0',
                      isActive ? 'text-accent' : 'text-fg-subtle group-hover:text-fg-muted',
                    )}
                  />
                  {item.label}
                </>
              )}
            </NavLink>
          </li>
        ))}
      </ul>
    </div>
  )
}

function SidebarContent({ onNavigate }: { readonly onNavigate?: (() => void) | undefined }) {
  return (
    <>
      <div className="flex h-16 shrink-0 items-center border-b border-line px-5">
        <Brand />
      </div>
      <nav aria-label="Primary" className="flex-1 overflow-y-auto px-3 py-6">
        {navigation.map((section) => (
          <NavigationGroup key={section.title} section={section} onNavigate={onNavigate} />
        ))}
      </nav>
      <p className="border-t border-line px-5 py-4 text-xs text-fg-subtle">
        Dashboard <span className="font-mono">v{__DASHBOARD_VERSION__}</span>
      </p>
    </>
  )
}

interface SidebarProps {
  /** Whether the navigation drawer is open on small screens. */
  readonly mobileOpen: boolean
  /** Close the drawer without navigating (Escape, close button, backdrop). */
  readonly onClose: () => void
  /** Close the drawer after a navigation link was followed. */
  readonly onNavigate: () => void
}

/**
 * Primary navigation: a fixed column on large screens and a modal drawer on
 * small screens. While the drawer is open the rest of the page is inert (see
 * AppShell), focus moves into the drawer, and Escape closes it.
 */
export function Sidebar({ mobileOpen, onClose, onNavigate }: SidebarProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!mobileOpen) {
      return
    }
    closeButtonRef.current?.focus()
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [mobileOpen, onClose])

  return (
    <>
      <aside className="hidden border-r border-line bg-surface lg:fixed lg:inset-y-0 lg:left-0 lg:z-40 lg:flex lg:w-64 lg:flex-col">
        <SidebarContent />
      </aside>

      <div id={MOBILE_NAVIGATION_ID} hidden={!mobileOpen} className="fixed inset-0 z-50 lg:hidden">
        <div aria-hidden="true" className="absolute inset-0 bg-black/70" onClick={onClose} />
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Navigation"
          className="relative flex h-full w-72 max-w-[85vw] flex-col border-r border-line bg-surface shadow-panel"
        >
          <button
            ref={closeButtonRef}
            type="button"
            aria-label="Close navigation"
            onClick={onClose}
            className="absolute top-4 right-3 rounded-md p-1.5 text-fg-muted hover:bg-surface-raised hover:text-fg"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
          <SidebarContent onNavigate={onNavigate} />
        </div>
      </div>
    </>
  )
}
