/** Steps that the end-to-end tests take in the dashboard, as an operator would. */
import { expect, type Locator, type Page } from '@playwright/test'

/** Sign in on the sign-in page with an operator token. */
export async function signIn(page: Page, token: string): Promise<void> {
  await page.goto('/sign-in')
  await page.getByLabel('Operator token').fill(token)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).not.toHaveURL(/\/sign-in$/)
  await expect(page.getByRole('banner').getByRole('button', { name: 'Sign out' })).toBeVisible()
}

/** The card of one integration on the Integrations page. */
export function integrationCard(page: Page, name: string): Locator {
  return page
    .getByRole('list', { name: 'Integrations' })
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { level: 3, name, exact: true }) })
}

/** Check the state that the Integrations page shows for one integration. */
export async function expectIntegration(page: Page, name: string, state: string): Promise<void> {
  await expect(integrationCard(page, name).getByText(state, { exact: true })).toBeVisible()
}

/** Open the first incident of the Incidents page. */
export async function openFirstIncident(page: Page): Promise<void> {
  await page.goto('/incidents')
  await page.getByRole('list', { name: 'Incidents' }).getByRole('link').first().click()
  await expect(page.getByRole('list', { name: 'Hypotheses' })).toBeVisible()
}
