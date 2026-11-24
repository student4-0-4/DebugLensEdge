import { useCallback, useEffect, useRef, useState } from 'react'
import { Outlet, useLocation } from 'react-router'

import { Sidebar } from './Sidebar'
import { TopBar } from './TopBar'

/** Matches Tailwind's `lg` breakpoint, where the sidebar becomes a fixed column. */
const DESKTOP_MEDIA_QUERY = '(min-width: 64rem)'

/** Application layout: skip link, sidebar navigation, top bar, and page outlet. */
export function AppShell() {
  const [navigationOpen, setNavigationOpen] = useState(false)
  const menuButtonRef = useRef<HTMLButtonElement>(null)
  const mainRef = useRef<HTMLElement>(null)
  const restoreFocusToMenuButton = useRef(false)
  const { pathname } = useLocation()
  const previousPathname = useRef(pathname)

  // Focus moves run after the drawer has closed: while it is open the page
  // content is inert and cannot receive focus.
  useEffect(() => {
    if (navigationOpen) {
      return
    }
    if (previousPathname.current !== pathname) {
      // After client-side navigation, continue from the new page's content.
      previousPathname.current = pathname
      mainRef.current?.focus()
    } else if (restoreFocusToMenuButton.current) {
      // The drawer was dismissed without navigating: return to its toggle.
      menuButtonRef.current?.focus()
    }
    restoreFocusToMenuButton.current = false
  }, [pathname, navigationOpen])

  // The drawer only exists on small screens: close it when the viewport grows.
  useEffect(() => {
    if (!navigationOpen) {
      return
    }
    const desktop = window.matchMedia(DESKTOP_MEDIA_QUERY)
    const closeOnDesktop = () => {
      if (desktop.matches) {
        setNavigationOpen(false)
      }
    }
    desktop.addEventListener('change', closeOnDesktop)
    return () => {
      desktop.removeEventListener('change', closeOnDesktop)
    }
  }, [navigationOpen])

  const toggleNavigation = useCallback(() => {
    setNavigationOpen((open) => !open)
  }, [])
  const closeNavigation = useCallback(() => {
    restoreFocusToMenuButton.current = true
    setNavigationOpen(false)
  }, [])
  const closeNavigationAfterNavigate = useCallback(() => {
    setNavigationOpen(false)
  }, [])

  return (
    <div className="min-h-dvh">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-60 focus:rounded-md focus:bg-accent-strong focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
      >
        Skip to main content
      </a>
      <Sidebar
        mobileOpen={navigationOpen}
        onClose={closeNavigation}
        onNavigate={closeNavigationAfterNavigate}
      />
      <div className="flex min-h-dvh flex-col lg:pl-64" inert={navigationOpen}>
        <TopBar
          navigationOpen={navigationOpen}
          onToggleNavigation={toggleNavigation}
          menuButtonRef={menuButtonRef}
        />
        <main
          id="main-content"
          ref={mainRef}
          tabIndex={-1}
          className="flex-1 px-4 py-8 outline-none sm:px-6 lg:px-10"
        >
          <div className="mx-auto w-full max-w-6xl">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
