import { createBrowserRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'

import { ApiHealthProvider } from '../features/api-health/ApiHealthProvider'
import { routes } from './routes'

const router = createBrowserRouter(routes)

/** Root component: shared API health state around the router. */
export function App() {
  return (
    <ApiHealthProvider>
      <RouterProvider router={router} />
    </ApiHealthProvider>
  )
}
