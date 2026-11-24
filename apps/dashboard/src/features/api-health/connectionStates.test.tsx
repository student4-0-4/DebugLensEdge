import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  hangingFetch,
  healthyFetch,
  jsonResponse,
  stubFetch,
  unreachableFetch,
} from '../../test/fetchStubs'
import { renderApp } from '../../test/renderApp'

function apiPanel(): HTMLElement {
  return screen.getByRole('region', { name: 'API connection' })
}

describe('API connection state in the dashboard', () => {
  it('shows Connecting until the first answer arrives', () => {
    renderApp({ fetchFn: hangingFetch() })

    expect(screen.getByRole('status')).toHaveTextContent('API Connecting')
    expect(within(apiPanel()).getByText('Contacting the API…')).toBeInTheDocument()
  })

  it('shows Connected with the service and version reported by the API', async () => {
    renderApp({ fetchFn: healthyFetch('0.1.0') })

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('API Connected')
    })
    expect(within(apiPanel()).getByText('debuglens-api')).toBeInTheDocument()
    expect(within(apiPanel()).getByText('0.1.0')).toBeInTheDocument()
  })

  it('shows Disconnected with guidance when the API is unreachable', async () => {
    renderApp({ fetchFn: unreachableFetch() })

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('API Disconnected')
    })
    const panel = apiPanel()
    expect(within(panel).getByText('The dashboard cannot reach the API.')).toBeInTheDocument()
    expect(within(panel).getByText('uv run debuglens-api')).toBeInTheDocument()
    expect(within(panel).getByText('DEBUGLENS_API_CORS_ALLOWED_ORIGINS')).toBeInTheDocument()
  })

  it('shows Error when the API answers with an HTTP error', async () => {
    renderApp({ fetchFn: stubFetch(() => jsonResponse({ detail: 'boom' }, 500)) })

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('API Error')
    })
    expect(within(apiPanel()).getByText('The API responded with HTTP 500.')).toBeInTheDocument()
  })

  it('shows Error when a different service answers', async () => {
    renderApp({
      fetchFn: stubFetch(() => jsonResponse({ status: 'ok', service: 'other', version: '9' })),
    })

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('API Error')
    })
    expect(
      within(apiPanel()).getByText('The response does not match the DebugLens health contract.'),
    ).toBeInTheDocument()
  })

  it('re-checks immediately when "Check now" is pressed', async () => {
    const fetchFn = unreachableFetch()
    const { user } = renderApp({ fetchFn })
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('API Disconnected')
    })
    const callsBefore = fetchFn.mock.calls.length

    await user.click(within(apiPanel()).getByRole('button', { name: 'Check now' }))

    await waitFor(() => {
      expect(fetchFn).toHaveBeenCalledTimes(callsBefore + 1)
    })
  })

  it('shows the live API version on the settings page', async () => {
    renderApp({ path: '/settings', fetchFn: healthyFetch('0.1.0') })

    const panel = await screen.findByRole('region', { name: 'API' })
    await waitFor(() => {
      expect(within(panel).getByText('0.1.0')).toBeInTheDocument()
    })
    expect(within(panel).getByText('Connected')).toBeInTheDocument()
  })
})
