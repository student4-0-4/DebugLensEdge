/** What each operator role may do (ADR-016): the API decides, and the dashboard follows. */
import { expect, test } from '@playwright/test'

import { openFirstIncident, signIn } from './dashboard'
import { addOperator, uniqueName } from './stack'

test('a viewer reads the incident but neither exports it nor reads the audit log', async ({
  page,
}) => {
  await signIn(page, addOperator(uniqueName('viewer'), 'viewer'))
  await openFirstIncident(page)

  await expect(
    page.getByText('Your role, viewer, does not permit exporting capsules'),
  ).toBeVisible()
  await expect(page.getByRole('button', { name: 'Export capsule' })).toHaveCount(0)

  await page.goto('/audit-log')
  await expect(
    page.getByRole('heading', { level: 2, name: 'Only administrators read the audit log' }),
  ).toBeVisible()
})

test('a responder exports capsules but does not read the audit log', async ({ page }) => {
  await signIn(page, addOperator(uniqueName('responder'), 'responder'))
  await openFirstIncident(page)

  await expect(page.getByRole('button', { name: 'Export capsule' })).toBeEnabled()

  await page.goto('/audit-log')
  await expect(
    page.getByRole('heading', { level: 2, name: 'Only administrators read the audit log' }),
  ).toBeVisible()
})
