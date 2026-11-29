/**
 * Every page on a phone and on a desktop: no horizontal scrolling, a usable
 * navigation drawer, and keyboard access. Screenshots of each page go to the
 * test's output directory for review.
 */
import { expect, test, type Page } from '@playwright/test'

import { signIn } from './dashboard'
import { addOperator, uniqueName } from './stack'

const PAGES = [
  { path: '/', heading: 'Overview' },
  { path: '/devices', heading: 'Devices' },
  { path: '/events', heading: 'Events' },
  { path: '/findings', heading: 'Findings' },
  { path: '/incidents', heading: 'Incidents' },
  { path: '/rules', heading: 'Rules' },
  { path: '/integrations', heading: 'Integrations' },
  { path: '/audit-log', heading: 'Audit log' },
  { path: '/settings', heading: 'Settings' },
] as const

let token = ''

test.beforeAll(() => {
  token = addOperator(uniqueName('admin'), 'admin')
})

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
}

async function visitEveryPage(page: Page, screen: string): Promise<void> {
  for (const { path, heading } of PAGES) {
    await page.goto(path)
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible()
    await page.waitForLoadState('networkidle')
    expect(await horizontalOverflow(page), `${path} scrolls sideways`).toBeLessThanOrEqual(0)
    const name = path === '/' ? 'overview' : path.slice(1)
    await page.screenshot({ path: test.info().outputPath(`${screen}-${name}.png`), fullPage: true })
  }
}

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('every page fits the screen', async ({ page }) => {
    await signIn(page, token)
    await visitEveryPage(page, 'phone')
  })

  test('the top bar keeps its controls on one line', async ({ page }) => {
    await signIn(page, token)
    const banner = page.getByRole('banner')

    for (const control of [
      banner.getByRole('button', { name: 'Open navigation' }),
      banner.getByRole('button', { name: 'Sign out' }),
      banner.getByRole('status'),
    ]) {
      const box = await control.boundingBox()
      expect(box?.height ?? Infinity).toBeLessThan(40)
    }
    await expect(banner.getByRole('link', { name: /DebugLens Edge/ })).toBeVisible()
  })

  test('the navigation opens as a drawer and closes with Escape', async ({ page }) => {
    await signIn(page, token)
    const open = page.getByRole('button', { name: 'Open navigation' })

    await open.click()
    const drawer = page.getByRole('dialog', { name: 'Navigation' })
    await expect(drawer).toBeVisible()
    await expect(page.getByRole('button', { name: 'Close navigation' })).toBeFocused()
    await drawer.getByRole('link', { name: 'Integrations' }).click()

    await expect(page.getByRole('heading', { level: 1, name: 'Integrations' })).toBeVisible()
    await expect(drawer).toBeHidden()

    await open.click()
    await page.keyboard.press('Escape')
    await expect(drawer).toBeHidden()
    await expect(open).toBeFocused()
  })
})

test.describe('on a desktop', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('every page fits the screen', async ({ page }) => {
    await signIn(page, token)
    await visitEveryPage(page, 'desktop')
  })

  test('the keyboard reaches the content first', async ({ page }) => {
    await signIn(page, token)
    await page.goto('/integrations')
    await expect(page.getByRole('heading', { level: 1, name: 'Integrations' })).toBeVisible()

    await page.keyboard.press('Tab')
    const skip = page.getByRole('link', { name: 'Skip to main content' })
    await expect(skip).toBeFocused()
    await page.keyboard.press('Enter')

    await expect(page.getByRole('main')).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(page.getByRole('button', { name: 'Refresh' })).toBeFocused()
  })
})
