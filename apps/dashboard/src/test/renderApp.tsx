import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { routes } from '../app/routes'
import { ApiHealthMonitor } from '../features/api-health/apiHealthMonitor'
import { ApiHealthProvider } from '../features/api-health/ApiHealthProvider'
import { healthyFetch } from './fetchStubs'

export const TEST_HEALTH_URL = 'http://127.0.0.1:8000/api/v1/health/live'

interface RenderAppOptions {
  /** Initial location. */
  readonly path?: string
  /** Backs the API health monitor; a healthy API by default. */
  readonly fetchFn?: typeof fetch
}

/** Render the full application (shell and routes) at `path`, like main.tsx does. */
export function renderApp({ path = '/', fetchFn = healthyFetch() }: RenderAppOptions = {}) {
  const monitor = new ApiHealthMonitor({
    healthUrl: TEST_HEALTH_URL,
    fetchFn,
    intervalMs: 60_000,
    timeoutMs: 1_000,
  })
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const user = userEvent.setup()
  const view = render(
    <StrictMode>
      <ApiHealthProvider monitor={monitor}>
        <RouterProvider router={router} />
      </ApiHealthProvider>
    </StrictMode>,
  )
  return { ...view, user, router, monitor }
}
