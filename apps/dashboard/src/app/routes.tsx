import type { RouteObject } from 'react-router'

import { AppShell } from '../components/layout/AppShell'
import { AuditLogPage } from '../pages/AuditLogPage'
import { DevicesPage } from '../pages/DevicesPage'
import { EventsPage } from '../pages/EventsPage'
import { FindingsPage } from '../pages/FindingsPage'
import { IncidentPage } from '../pages/IncidentPage'
import { IncidentsPage } from '../pages/IncidentsPage'
import { IntegrationsPage } from '../pages/IntegrationsPage'
import { NotFoundPage } from '../pages/NotFoundPage'
import { OverviewPage } from '../pages/OverviewPage'
import { RouteErrorPage } from '../pages/RouteErrorPage'
import { RulesPage } from '../pages/RulesPage'
import { SettingsPage } from '../pages/SettingsPage'
import { SignInPage } from '../pages/SignInPage'

/**
 * Route table, shared by the browser router and the tests (memory router).
 * Pages render inside the application shell; a failing page shows an error
 * inside the shell, so navigation keeps working.
 */
export const routes: RouteObject[] = [
  {
    path: '/',
    element: <AppShell />,
    errorElement: <RouteErrorPage standalone />,
    children: [
      {
        errorElement: <RouteErrorPage />,
        children: [
          { index: true, element: <OverviewPage /> },
          { path: 'devices', element: <DevicesPage /> },
          { path: 'events', element: <EventsPage /> },
          { path: 'findings', element: <FindingsPage /> },
          { path: 'incidents', element: <IncidentsPage /> },
          { path: 'incidents/:incidentId', element: <IncidentPage /> },
          { path: 'rules', element: <RulesPage /> },
          { path: 'integrations', element: <IntegrationsPage /> },
          { path: 'audit-log', element: <AuditLogPage /> },
          { path: 'settings', element: <SettingsPage /> },
          { path: 'sign-in', element: <SignInPage /> },
          { path: '*', element: <NotFoundPage /> },
        ],
      },
    ],
  },
]
