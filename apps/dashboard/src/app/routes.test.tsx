import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { renderApp } from '../test/renderApp'

const pages = [
  { path: '/', heading: 'Overview' },
  { path: '/devices', heading: 'Devices' },
  { path: '/events', heading: 'Events' },
  { path: '/findings', heading: 'Findings' },
  { path: '/incidents', heading: 'Incidents' },
  { path: '/rules', heading: 'Rules' },
  { path: '/settings', heading: 'Settings' },
] as const

function primaryNavigation(): HTMLElement {
  return screen.getByRole('navigation', { name: 'Primary' })
}

describe('routing', () => {
  it.each(pages)('renders the $heading page at $path', async ({ path, heading }) => {
    renderApp({ path })

    expect(await screen.findByRole('heading', { level: 1, name: heading })).toBeInTheDocument()
    expect(document.title).toBe(`${heading} · DebugLens Edge`)
  })

  it('navigates to every page from the sidebar', async () => {
    const { user, router } = renderApp()

    for (const { path, heading } of pages) {
      await user.click(within(primaryNavigation()).getByRole('link', { name: heading }))

      expect(await screen.findByRole('heading', { level: 1, name: heading })).toBeInTheDocument()
      expect(router.state.location.pathname).toBe(path)
    }
  })

  it('marks only the current page in the navigation', async () => {
    renderApp({ path: '/events' })
    await screen.findByRole('heading', { level: 1, name: 'Events' })

    const navigation = primaryNavigation()
    expect(within(navigation).getByRole('link', { name: 'Events' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(navigation).getByRole('link', { name: 'Overview' })).not.toHaveAttribute(
      'aria-current',
    )
  })

  it('moves focus to the page content after navigating', async () => {
    const { user } = renderApp()

    await user.click(within(primaryNavigation()).getByRole('link', { name: 'Rules' }))
    await screen.findByRole('heading', { level: 1, name: 'Rules' })

    expect(screen.getByRole('main')).toHaveFocus()
  })

  it('offers a skip link to the main content', () => {
    renderApp()

    expect(screen.getByRole('link', { name: 'Skip to main content' })).toHaveAttribute(
      'href',
      '#main-content',
    )
  })

  it('shows a not-found page for unknown addresses', async () => {
    renderApp({ path: '/no-such-page' })

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Page not found' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to the overview' })).toHaveAttribute('href', '/')
  })
})

describe('pages for signed-in operators', () => {
  it.each([
    ['/devices', 'Sign in to see devices'],
    ['/events', 'Sign in to see events'],
    ['/findings', 'Sign in to see findings'],
    ['/rules', 'Sign in to see rules'],
  ])('%s asks visitors who are not signed in to sign in', async (path, title) => {
    renderApp({ path })

    expect(await screen.findByRole('heading', { level: 2, name: title })).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Sign in' }).length).toBeGreaterThan(0)
  })
})

describe('pages without an implemented data source', () => {
  it.each([['/incidents', 'Incident analysis is not active']])(
    '%s says plainly that the capability is not available',
    async (path, title) => {
      renderApp({ path })

      expect(await screen.findByRole('heading', { level: 2, name: title })).toBeInTheDocument()
    },
  )

  it('never presents an empty incident list as an all-clear', async () => {
    renderApp({ path: '/incidents' })

    const heading = await screen.findByRole('heading', {
      level: 2,
      name: 'Incident analysis is not active',
    })
    expect(heading.parentElement).toHaveTextContent(
      'does not mean that your devices are healthy or secure',
    )
  })
})

describe('navigation on small screens', () => {
  it('opens a drawer that closes with Escape and returns focus to the toggle', async () => {
    const { user } = renderApp()
    const toggle = screen.getByRole('button', { name: 'Open navigation' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('dialog', { name: 'Navigation' })).not.toBeInTheDocument()

    await user.click(toggle)

    const drawer = screen.getByRole('dialog', { name: 'Navigation' })
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(within(drawer).getByRole('button', { name: 'Close navigation' })).toHaveFocus()

    await user.keyboard('{Escape}')

    expect(screen.queryByRole('dialog', { name: 'Navigation' })).not.toBeInTheDocument()
    expect(toggle).toHaveFocus()
  })

  it('closes the drawer after following a link', async () => {
    const { user } = renderApp()
    await user.click(screen.getByRole('button', { name: 'Open navigation' }))

    const drawer = screen.getByRole('dialog', { name: 'Navigation' })
    await user.click(within(drawer).getByRole('link', { name: 'Settings' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Navigation' })).not.toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveFocus()
  })
})
