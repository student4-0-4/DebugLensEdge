/**
 * A fresh installation: no devices and no events yet. These tests run before
 * the incident story is sent (the `fresh` project).
 */
import { expect, test } from '@playwright/test'

import { expectIntegration, signIn } from './dashboard'
import { addOperator, uniqueName } from './stack'

let token = ''

test.beforeAll(() => {
  token = addOperator(uniqueName('fresh-admin'), 'admin')
})

test('pages say what is missing instead of showing data', async ({ page }) => {
  await signIn(page, token)

  await page.goto('/devices')
  await expect(page.getByText('No devices are registered yet.')).toBeVisible()
  await page.goto('/events')
  await expect(page.getByText('No stored events match these filters.')).toBeVisible()
  await page.goto('/findings')
  await expect(page.getByText('No findings match these filters.')).toBeVisible()
  await page.goto('/incidents')
  await expect(page.getByText('No incidents match these filters.')).toBeVisible()
  await expect(
    page.getByText(/does not mean that your devices are healthy or secure/),
  ).toBeVisible()
})

test('integrations are reported as set up or not, never as working', async ({ page }) => {
  await signIn(page, token)
  await page.goto('/integrations')

  await expectIntegration(page, 'Database (SQLite)', 'Connected')
  await expectIntegration(page, 'HTTP ingestion (POST /api/v1/events)', 'Not configured')
  await expectIntegration(page, 'DebugLens SDK', 'Not configured')
  await expectIntegration(page, 'MQTT bridge', 'Not configured')
  await expectIntegration(page, 'OpenTelemetry logs (OTLP/HTTP)', 'Not configured')
  await expectIntegration(page, 'OpenTelemetry traces and metrics', 'Unsupported')
  await expectIntegration(page, 'AI analysis', 'Disabled')
  await expect(page.getByText('Since the API started:')).toHaveCount(0)
})
