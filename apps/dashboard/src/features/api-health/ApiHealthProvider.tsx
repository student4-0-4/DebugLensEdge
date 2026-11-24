import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'

import { apiUrl } from '../../lib/config'
import { ApiHealthContext, type ApiHealthContextValue } from './apiHealthContext'
import { ApiHealthMonitor } from './apiHealthMonitor'
import { HEALTH_LIVE_PATH } from './healthClient'

interface ApiHealthProviderProps {
  readonly children: ReactNode
  /** Injected in tests; by default the configured API is polled. */
  readonly monitor?: ApiHealthMonitor | undefined
}

/**
 * Polls the API liveness endpoint while the page is visible and shares the
 * result with the whole application (one poller, many consumers).
 */
export function ApiHealthProvider({ children, monitor: injected }: ApiHealthProviderProps) {
  const [monitor] = useState(
    () => injected ?? new ApiHealthMonitor({ healthUrl: apiUrl(HEALTH_LIVE_PATH) }),
  )

  useEffect(() => {
    const syncWithVisibility = () => {
      if (document.visibilityState === 'hidden') {
        monitor.stop()
      } else {
        monitor.start()
      }
    }
    syncWithVisibility()
    document.addEventListener('visibilitychange', syncWithVisibility)
    return () => {
      document.removeEventListener('visibilitychange', syncWithVisibility)
      monitor.stop()
    }
  }, [monitor])

  const snapshot = useSyncExternalStore(monitor.subscribe, monitor.getSnapshot, monitor.getSnapshot)
  const checkNow = useCallback(() => {
    void monitor.checkNow()
  }, [monitor])

  const value = useMemo<ApiHealthContextValue>(
    () => ({ ...snapshot, healthUrl: monitor.healthUrl, intervalMs: monitor.intervalMs, checkNow }),
    [snapshot, monitor, checkNow],
  )

  return <ApiHealthContext value={value}>{children}</ApiHealthContext>
}
