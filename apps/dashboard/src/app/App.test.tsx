import { render, screen, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { HEALTH_LIVE_PATH } from '../features/api-health/healthClient'
import { apiUrl } from '../lib/config'
import { healthyFetch } from '../test/fetchStubs'
import { App } from './App'

describe('App', () => {
  it('renders the overview and polls the configured API health endpoint', async () => {
    const fetchFn = healthyFetch()
    vi.stubGlobal('fetch', fetchFn)

    render(
      <StrictMode>
        <App />
      </StrictMode>,
    )

    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('API Connected')
    })
    expect(fetchFn).toHaveBeenCalledWith(apiUrl(HEALTH_LIVE_PATH), expect.anything())
  })
})
