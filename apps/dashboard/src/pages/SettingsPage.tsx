import { ServerCog } from 'lucide-react'

import { Detail } from '../components/ui/Detail'
import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import { useApiHealth } from '../features/api-health/apiHealthContext'
import { connectionStatusPresentation } from '../features/api-health/connectionStatus'
import { apiConfig } from '../lib/config'
import { formatSeconds } from '../lib/format'

export function SettingsPage() {
  const api = useApiHealth()
  const presentation = connectionStatusPresentation[api.status]

  return (
    <>
      <PageHeader
        title="Settings"
        description="Configuration of this dashboard and its connection to the API (read-only)."
      />
      {apiConfig.configurationWarning ? (
        <div
          role="alert"
          className="mb-6 rounded-lg border border-warning/30 bg-warning/5 p-4 text-sm text-warning"
        >
          {apiConfig.configurationWarning}
        </div>
      ) : null}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Panel title="Dashboard" description="Build information of this dashboard.">
          <dl className="space-y-4">
            <Detail term="Version" value={__DASHBOARD_VERSION__} mono />
            <Detail term="Build mode" value={import.meta.env.MODE} mono />
            <Detail
              term="API base URL"
              value={apiConfig.baseUrl === '' ? 'Same origin as the dashboard' : apiConfig.baseUrl}
              mono={apiConfig.baseUrl !== ''}
            />
          </dl>
        </Panel>
        <Panel
          title="API"
          description="The connection shared by every page."
          actions={
            <StatusBadge tone={presentation.tone} pulse={presentation.pulse}>
              {presentation.label}
            </StatusBadge>
          }
        >
          <dl className="space-y-4">
            <Detail term="Liveness endpoint" value={api.healthUrl} mono />
            <Detail
              term="API version"
              value={api.health?.version ?? 'Unknown while not connected'}
              mono={api.health !== null}
            />
            <Detail term="Check interval" value={formatSeconds(api.intervalMs)} />
          </dl>
        </Panel>
      </div>
      <div className="mt-6">
        <EmptyState icon={ServerCog} title="Settings cannot be changed here yet">
          <p>
            The API is configured with <code>DEBUGLENS_API_*</code> environment variables, and the
            dashboard with <code>VITE_DEBUGLENS_API_BASE_URL</code> at build time. Every variable is
            documented in <code>.env.example</code> at the root of the repository.
          </p>
        </EmptyState>
      </div>
    </>
  )
}
