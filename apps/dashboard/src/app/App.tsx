import { createBrowserRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'

import { ApiHealthProvider } from '../features/api-health/ApiHealthProvider'
import { OperatorSessionProvider } from '../features/operator-session/OperatorSessionProvider'
import { routes } from './routes'

const router = createBrowserRouter(routes)

/** Root component: shared API health and operator session around the router. */
export function App() {
  return (
    <ApiHealthProvider>
      <OperatorSessionProvider>
        <RouterProvider router={router} />
      </OperatorSessionProvider>
    </ApiHealthProvider>
  )
}
