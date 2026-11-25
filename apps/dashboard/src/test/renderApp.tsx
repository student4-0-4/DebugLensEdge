import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { routes } from '../app/routes'
import { ApiHealthMonitor } from '../features/api-health/apiHealthMonitor'
import { ApiHealthProvider } from '../features/api-health/ApiHealthProvider'
import { OperatorSessionProvider } from '../features/operator-session/OperatorSessionProvider'
import { OperatorSessionStore } from '../features/operator-session/sessionStore'
import type { OperatorSession } from '../features/operator-session/types'
import { healthyFetch, unreachableFetch } from './fetchStubs'

export const TEST_HEALTH_URL = 'http://127.0.0.1:8000/api/v1/health/live'

/** A well-formed operator token for tests (the stubbed API decides whether it is valid). */
export const TEST_OPERATOR_TOKEN = `dlo_${'a'.repeat(43)}`

export const TEST_SESSION: OperatorSession = {
  token: TEST_OPERATOR_TOKEN,
  operatorName: 'alice',
}

interface RenderAppOptions {
  /** Initial location. */
  readonly path?: string
  /** Backs the API health monitor; a healthy API by default. */
  readonly fetchFn?: typeof fetch
  /** Backs the operator endpoints; an unreachable API by default. */
  readonly apiFetch?: typeof fetch
  /** Start signed in as this operator. */
  readonly session?: OperatorSession
}

/** Render the full application (shell and routes) at `path`, like main.tsx does. */
export function renderApp({
  path = '/',
  fetchFn = healthyFetch(),
  apiFetch = unreachableFetch(),
  session,
}: RenderAppOptions = {}) {
  const monitor = new ApiHealthMonitor({
    healthUrl: TEST_HEALTH_URL,
    fetchFn,
    intervalMs: 60_000,
    timeoutMs: 1_000,
  })
  const sessionStore = new OperatorSessionStore(window.sessionStorage)
  if (session !== undefined) {
    sessionStore.signIn(session)
  }
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const user = userEvent.setup()
  const view = render(
    <StrictMode>
      <ApiHealthProvider monitor={monitor}>
        <OperatorSessionProvider store={sessionStore} fetchFn={apiFetch}>
          <RouterProvider router={router} />
        </OperatorSessionProvider>
      </ApiHealthProvider>
    </StrictMode>,
  )
  return { ...view, user, router, monitor, sessionStore }
}
