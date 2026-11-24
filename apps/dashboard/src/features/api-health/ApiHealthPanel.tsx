import { RefreshCw } from 'lucide-react'

import { Button } from '../../components/ui/Button'
import { Detail } from '../../components/ui/Detail'
import { LoadingState } from '../../components/ui/LoadingState'
import { Panel } from '../../components/ui/Panel'
import { StatusBadge } from '../../components/ui/StatusBadge'
import { cx } from '../../lib/cx'
import { formatMilliseconds, formatSeconds, formatTime } from '../../lib/format'
import { useApiHealth } from './apiHealthContext'
import { connectionStatusPresentation } from './connectionStatus'

function isCrossOrigin(url: string): boolean {
  return new URL(url, window.location.href).origin !== window.location.origin
}

function DisconnectedHelp({
  problem,
  healthUrl,
}: {
  readonly problem: string | null
  readonly healthUrl: string
}) {
  return (
    <div className="rounded-lg border border-critical/30 bg-critical/5 p-4 text-sm">
      <p className="font-medium text-critical">The dashboard cannot reach the API.</p>
      {problem ? <p className="mt-1 text-fg-muted">{problem}</p> : null}
      <ul className="mt-3 list-disc space-y-1 pl-5 text-fg-muted">
        <li>
          Start the API from the repository root with <code>uv run debuglens-api</code>, then check
          again.
        </li>
        {isCrossOrigin(healthUrl) ? (
          <li>
            If it is running, make sure this origin (<code>{window.location.origin}</code>) is
            listed in <code>DEBUGLENS_API_CORS_ALLOWED_ORIGINS</code>.
          </li>
        ) : null}
      </ul>
    </div>
  )
}

function ErrorHelp({ problem }: { readonly problem: string | null }) {
  return (
    <div className="rounded-lg border border-warning/30 bg-warning/5 p-4 text-sm">
      <p className="font-medium text-warning">The API answered, but not as expected.</p>
      {problem ? <p className="mt-1 text-fg-muted">{problem}</p> : null}
      <p className="mt-3 text-fg-muted">
        Check that <code>VITE_DEBUGLENS_API_BASE_URL</code> points to a DebugLens API and that the
        API logs show no errors.
      </p>
    </div>
  )
}

interface ApiHealthPanelProps {
  readonly className?: string | undefined
}

/** Detailed, live view of the API connection with a manual re-check. */
export function ApiHealthPanel({ className }: ApiHealthPanelProps) {
  const api = useApiHealth()
  const presentation = connectionStatusPresentation[api.status]

  return (
    <Panel
      title="API connection"
      description="Live result of the API liveness probe."
      className={className}
      actions={
        <StatusBadge tone={presentation.tone} pulse={presentation.pulse}>
          {presentation.label}
        </StatusBadge>
      }
    >
      <div className="space-y-5">
        {api.status === 'connecting' ? <LoadingState label="Contacting the API…" /> : null}
        {api.status === 'connected' && api.health ? (
          <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2">
            <Detail term="Service" value={api.health.service} mono />
            <Detail term="Version" value={api.health.version} mono />
            <Detail
              term="Response time"
              value={api.latencyMs === null ? 'Unknown' : formatMilliseconds(api.latencyMs)}
            />
            <Detail
              term="Last checked"
              value={api.lastCheckedAt ? formatTime(api.lastCheckedAt) : 'Never'}
            />
          </dl>
        ) : null}
        {api.status === 'disconnected' ? (
          <DisconnectedHelp problem={api.problem} healthUrl={api.healthUrl} />
        ) : null}
        {api.status === 'error' ? <ErrorHelp problem={api.problem} /> : null}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
          <p className="min-w-0 text-xs text-fg-subtle">
            <code className="break-all text-fg-muted">GET {api.healthUrl}</code>, checked every{' '}
            {formatSeconds(api.intervalMs)}
          </p>
          <Button onClick={api.checkNow} disabled={api.checking}>
            <RefreshCw
              aria-hidden="true"
              className={cx('size-4', api.checking && 'motion-safe:animate-spin')}
            />
            {api.checking ? 'Checking…' : 'Check now'}
          </Button>
        </div>
      </div>
    </Panel>
  )
}
