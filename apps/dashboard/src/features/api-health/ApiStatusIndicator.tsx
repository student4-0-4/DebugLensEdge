import { StatusBadge } from '../../components/ui/StatusBadge'
import { useApiHealth } from './apiHealthContext'
import { connectionStatusPresentation } from './connectionStatus'

/**
 * Compact connection state for the top bar. This is the application's single
 * live region for connection changes, so screen readers announce each change
 * once.
 */
export function ApiStatusIndicator() {
  const { status, health } = useApiHealth()
  const presentation = connectionStatusPresentation[status]

  return (
    <div role="status" className="flex items-center gap-2">
      <span
        aria-hidden="true"
        className="hidden text-xs font-medium tracking-wider text-fg-subtle uppercase sm:inline"
      >
        API
      </span>
      <StatusBadge tone={presentation.tone} pulse={presentation.pulse}>
        <span className="sr-only">API </span>
        {presentation.label}
      </StatusBadge>
      {status === 'connected' && health ? (
        <span className="hidden font-mono text-xs text-fg-subtle md:inline">v{health.version}</span>
      ) : null}
    </div>
  )
}
