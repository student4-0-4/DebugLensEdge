/** Signing in and out: tokens, the tab's session storage, and an unreachable API. */
import { expect, test } from '@playwright/test'

import { signIn } from './dashboard'
import { addOperator, API_URL, revokeOperator, uniqueName } from './stack'

test('tokens that are not operator tokens are refused', async ({ page }) => {
  await page.goto('/sign-in')
  const field = page.getByLabel('Operator token')
  const signInButton = page.getByRole('button', { name: 'Sign in' })

  // Well-formed values that no API issued.
  await field.fill(`dlt_${'x'.repeat(43)}`)
  await signInButton.click()
  await expect(page.getByRole('alert')).toContainText('This is not an operator token.')

  await field.fill(`dlo_${'x'.repeat(43)}`)
  await signInButton.click()
  await expect(page.getByRole('alert')).toContainText('The API did not accept this token.')
  await expect(page.getByRole('banner').getByRole('link', { name: 'Sign in' })).toBeVisible()
})

test('the token stays in this tab, across reloads, and nowhere else', async ({ page, context }) => {
  await signIn(page, addOperator(uniqueName('viewer'), 'viewer'))
  await page.goto('/devices')
  await page.reload()

  await expect(page.getByRole('row', { name: /gateway-01/ })).toBeVisible()
  const storage = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: Object.keys(window.sessionStorage),
  }))
  expect(storage).toEqual({ local: 0, session: ['debuglens.operator-session'] })
  expect(await context.cookies()).toEqual([])

  const otherTab = await context.newPage()
  await otherTab.goto('/devices')
  await expect(
    otherTab.getByRole('heading', { level: 2, name: 'Sign in to see devices' }),
  ).toBeVisible()
})

test('a revoked token signs the operator out', async ({ page }) => {
  const name = uniqueName('revoked')
  await signIn(page, addOperator(name, 'viewer'))
  await page.goto('/devices')
  await expect(page.getByRole('row', { name: /gateway-01/ })).toBeVisible()

  revokeOperator(name)
  await page.getByRole('button', { name: 'Refresh' }).click()

  await expect(
    page.getByRole('heading', { level: 2, name: 'Sign in to see devices' }),
  ).toBeVisible()
  await expect(page.getByText('the API no longer accepts your operator token')).toBeVisible()
  expect(await page.evaluate(() => window.sessionStorage.length)).toBe(0)
})

test('an unreachable API is reported, and the dashboard recovers', async ({ page }) => {
  await signIn(page, addOperator(uniqueName('viewer'), 'viewer'))
  const everyApiRequest = `${API_URL}/**`
  await page.route(everyApiRequest, (route) => route.abort('connectionrefused'))

  await page.goto('/devices')

  await expect(page.getByRole('alert')).toContainText('The API could not be reached')
  await expect(page.getByRole('banner')).toContainText('Disconnected')
  await expect(page.getByRole('banner').getByRole('button', { name: 'Sign out' })).toBeVisible()

  await page.unroute(everyApiRequest)
  await page.getByRole('button', { name: 'Refresh' }).click()

  await expect(page.getByRole('row', { name: /gateway-01/ })).toBeVisible()
  await page.goto('/')
  await expect(page.getByRole('banner')).toContainText('Connected')
})
