import type { StatusTone } from '../../components/ui/StatusBadge'
import type { ConnectionStatus } from './types'

interface ConnectionStatusPresentation {
  readonly label: string
  readonly tone: StatusTone
  readonly pulse: boolean
}

/**
 * How each connection state is shown. An unreachable backend means the
 * dashboard is blind, so it is critical; a reachable but misbehaving API is a
 * warning.
 */
export const connectionStatusPresentation: Record<ConnectionStatus, ConnectionStatusPresentation> =
  {
    connecting: { label: 'Connecting', tone: 'info', pulse: true },
    connected: { label: 'Connected', tone: 'success', pulse: false },
    disconnected: { label: 'Disconnected', tone: 'critical', pulse: false },
    error: { label: 'Error', tone: 'warning', pulse: false },
  }
