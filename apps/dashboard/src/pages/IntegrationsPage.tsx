import { RefreshCw } from 'lucide-react'
import { useState } from 'react'

import { Button } from '../components/ui/Button'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge, type StatusTone } from '../components/ui/StatusBadge'
import { INTEGRATIONS_PATH, parseIntegrations } from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import type {
  IntegrationReport,
  IntegrationState,
  IntegrationStatus,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

const statePresentation: Record<
  IntegrationState,
  { readonly label: string; readonly tone: StatusTone }
> = {
  connected: { label: 'Connected', tone: 'success' },
  disconnected: { label: 'Disconnected', tone: 'critical' },
  configured: { label: 'Configured', tone: 'info' },
  not_configured: { label: 'Not configured', tone: 'neutral' },
  disabled: { label: 'Disabled', tone: 'neutral' },
  unsupported: { label: 'Unsupported', tone: 'neutral' },
}

export function IntegrationsPage() {
  return (
    <>
      <PageHeader
        title="Integrations"
        description="How data reaches this installation, and whether it does: every state rests on a check or on traffic the API observed, never on configuration alone."
      />
      <RequireOperator
        what="integrations"
        explanation="The state of each integration is shown to operators only."
      >
        <IntegrationList />
      </RequireOperator>
    </>
  )
}

function IntegrationList() {
  const [reloadKey, setReloadKey] = useState(0)
  const request = useOperatorRequest(INTEGRATIONS_PATH, parseIntegrations, reloadKey)

  return (
    <Panel
      title="Integration status"
      description="Checked when this page loads. Traffic is counted by the API process since it started."
      actions={
        <Button
          onClick={() => {
            setReloadKey((key) => key + 1)
          }}
          disabled={request.status === 'loading'}
        >
          <RefreshCw aria-hidden="true" className="size-4" />
          Refresh
        </Button>
      }
    >
      {request.status === 'loading' ? <LoadingState label="Checking integrations…" /> : null}
      {request.status === 'failed' ? (
        <p role="alert" className="text-sm text-critical">
          The integration status could not be loaded. {request.reason}
        </p>
      ) : null}
      {request.status === 'ready' ? <IntegrationCards report={request.data} /> : null}
    </Panel>
  )
}

function IntegrationCards({ report }: { readonly report: IntegrationReport }) {
  const minutes = Math.round(report.windowSeconds / 60)
  return (
    <div className="space-y-3">
      <p className="text-xs text-fg-subtle">
        Checked <time dateTime={report.checkedAt}>{formatDateTime(report.checkedAt)}</time>; the API
        has counted traffic since{' '}
        <time dateTime={report.apiStartedAt}>{formatDateTime(report.apiStartedAt)}</time>. Connected
        means activity within the last {String(minutes)} minutes.
      </p>
      <ul className="grid gap-3 md:grid-cols-2" aria-label="Integrations">
        {report.integrations.map((integration) => (
          <IntegrationCard key={integration.integration} integration={integration} />
        ))}
      </ul>
    </div>
  )
}

function IntegrationCard({ integration }: { readonly integration: IntegrationStatus }) {
  const presentation = statePresentation[integration.state]
  const counted = integration.requests !== null && integration.requests > 0
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <h3 className="text-sm font-semibold text-fg">{integration.name}</h3>
        <StatusBadge tone={presentation.tone} className="ml-auto">
          {presentation.label}
        </StatusBadge>
      </div>
      <p className="mt-2 text-sm text-fg-muted">{integration.summary}</p>
      {integration.nextStep === null || integration.state === 'connected' ? null : (
        <p className="mt-2 text-sm text-fg-muted">
          <span className="font-medium text-fg">Next step:</span> {integration.nextStep}
        </p>
      )}
      {integration.lastActivityAt === null ? null : (
        <p className="mt-2 text-xs text-fg-subtle">
          Latest activity{' '}
          <time dateTime={integration.lastActivityAt}>
            {formatDateTime(integration.lastActivityAt)}
          </time>
          .
        </p>
      )}
      {counted ? (
        <p className="mt-1 text-xs text-fg-subtle">
          Since the API started: {plural(integration.requests, 'request')},{' '}
          {plural(integration.events ?? 0, 'stored event')}, from{' '}
          {plural(integration.devices ?? 0, 'device')}.
        </p>
      ) : null}
    </li>
  )
}

function plural(count: number, noun: string): string {
  return `${String(count)} ${noun}${count === 1 ? '' : 's'}`
}
