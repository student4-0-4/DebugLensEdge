import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { renderApp } from '../test/renderApp'

describe('OverviewPage', () => {
  it('states which capabilities exist and which are only planned', async () => {
    renderApp()

    const panel = await screen.findByRole('region', { name: 'Release capabilities' })
    const statusOf = (name: string) => {
      const item = within(panel).getByText(name).closest('li')
      if (item === null) {
        throw new Error(`No list item for ${name}`)
      }
      return item
    }

    expect(statusOf('Event contract v1.0')).toHaveTextContent('Available')
    expect(statusOf('Python SDK')).toHaveTextContent('Available')
    expect(statusOf('Event validation endpoint')).toHaveTextContent('Available')
    expect(statusOf('Event ingestion')).toHaveTextContent('Available')
    expect(statusOf('Device registration')).toHaveTextContent('Available')
    expect(statusOf('MQTT bridge')).toHaveTextContent('Available')
    expect(statusOf('OpenTelemetry log ingestion')).toHaveTextContent('Available')
    expect(statusOf('Browsing devices and events')).toHaveTextContent('Available')
    expect(statusOf('Event retention')).toHaveTextContent('Available')
    expect(statusOf('PostgreSQL storage')).toHaveTextContent('Available')
    expect(statusOf('Detection rules')).toHaveTextContent('Available')
    expect(statusOf('Statistical anomaly detection')).toHaveTextContent('Available')
    expect(statusOf('Incident correlation')).toHaveTextContent('Available')
    expect(statusOf('Incident Capsule')).toHaveTextContent('Available')
    expect(statusOf('Optional AI analysis')).toHaveTextContent('Available')
    expect(statusOf('Integration status')).toHaveTextContent('Available')
    expect(statusOf('Device simulator')).toHaveTextContent('Available')
    expect(statusOf('Operator roles and audit log')).toHaveTextContent('Available')
    expect(panel).not.toHaveTextContent(/Phase \d/)
  })
})
