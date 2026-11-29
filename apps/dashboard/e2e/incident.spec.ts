/** The full workflow, as an administrator: from a device's events to an exported capsule. */
import { readFileSync } from 'node:fs'

import { expect, test } from '@playwright/test'

import { expectIntegration, integrationCard, openFirstIncident, signIn } from './dashboard'
import { addOperator, uniqueName } from './stack'

let name = ''
let token = ''

test.beforeAll(() => {
  name = uniqueName('admin')
  token = addOperator(name, 'admin')
})

test('the device, its events, and the findings are listed', async ({ page }) => {
  await signIn(page, token)

  await page.goto('/devices')
  const device = page.getByRole('row', { name: /gateway-01/ })
  await expect(device).toContainText('Active')

  await page.goto('/events')
  await expect(page.getByText('fan.stalled').first()).toBeVisible()
  await expect(page.getByText('app.sensor_read_failed').first()).toBeVisible()

  await page.goto('/findings')
  const findings = page.getByRole('list', { name: 'Findings' })
  for (const title of [
    'Device overheating',
    'Burst of application errors',
    'Unusual temperature',
  ]) {
    await expect(findings.getByText(title, { exact: true })).toBeVisible()
  }
  await expect(page.getByText('3 findings, no older ones.')).toBeVisible()
})

test('the incident explains itself and leaves as a capsule', async ({ page }) => {
  await signIn(page, token)
  await openFirstIncident(page)

  await expect(page.getByRole('list', { name: 'Hypotheses' }).locator(':scope > li')).toHaveCount(3)
  await expect(
    page.getByRole('list', { name: 'Findings of this incident' }).locator(':scope > li'),
  ).toHaveCount(3)

  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export capsule' }).click()
  const capsule = await download
  expect(capsule.suggestedFilename()).toMatch(/^debuglens-capsule-[0-9a-f-]{36}\.zip$/)
  const path = test.info().outputPath('capsule.zip')
  await capsule.saveAs(path)
  expect([...readFileSync(path).subarray(0, 4)]).toEqual([0x50, 0x4b, 0x03, 0x04]) // a ZIP file
  await expect(page.getByRole('status').filter({ hasText: 'handed to your browser' })).toBeVisible()

  await page.goto('/audit-log')
  const entry = page
    .getByRole('row')
    .filter({ hasText: 'Capsule export' })
    .filter({ hasText: name })
  await expect(entry).toHaveCount(1)
})

test('the story shows as SDK traffic on the Integrations page', async ({ page }) => {
  await signIn(page, token)
  await page.goto('/integrations')

  await expectIntegration(page, 'HTTP ingestion (POST /api/v1/events)', 'Connected')
  await expectIntegration(page, 'DebugLens SDK', 'Connected')
  await expect(integrationCard(page, 'DebugLens SDK')).toContainText('from 1 device.')
  await expectIntegration(page, 'MQTT bridge', 'Not configured')
  await expectIntegration(page, 'OpenTelemetry logs (OTLP/HTTP)', 'Configured')
})
