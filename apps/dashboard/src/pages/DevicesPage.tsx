import { RefreshCw } from 'lucide-react'
import { useState } from 'react'

import { Button } from '../components/ui/Button'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import { DEVICES_PATH, parseDevices } from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import type { DeviceInfo } from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import { formatDateTime } from '../lib/format'

export function DevicesPage() {
  return (
    <>
      <PageHeader
        title="Devices"
        description="Devices registered with this installation and the events stored for each."
      />
      <RequireOperator what="devices">
        <DeviceInventory />
      </RequireOperator>
    </>
  )
}

function DeviceInventory() {
  const [reloadKey, setReloadKey] = useState(0)
  const request = useOperatorRequest(DEVICES_PATH, parseDevices, reloadKey)

  return (
    <Panel
      title="Registered devices"
      description="Devices are registered on the API host with debuglens-api devices add <device-id>."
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
      {request.status === 'loading' ? <LoadingState label="Loading devices…" /> : null}
      {request.status === 'failed' ? (
        <p role="alert" className="text-sm text-critical">
          The devices could not be loaded. {request.reason}
        </p>
      ) : null}
      {request.status === 'ready' ? <DeviceTable devices={request.data} /> : null}
    </Panel>
  )
}

function DeviceTable({ devices }: { readonly devices: readonly DeviceInfo[] }) {
  if (devices.length === 0) {
    return (
      <p className="text-sm text-fg-muted">
        No devices are registered yet. Register one on the API host with{' '}
        <code>debuglens-api devices add &lt;device-id&gt;</code>.
      </p>
    )
  }
  return (
    <div className="-mx-5 overflow-x-auto px-5">
      <table className="w-full min-w-[42rem] text-left text-sm">
        <caption className="sr-only">Registered devices</caption>
        <thead className="text-xs tracking-wider text-fg-subtle uppercase">
          <tr>
            <th scope="col" className="pr-4 pb-2 font-medium">
              Device
            </th>
            <th scope="col" className="pr-4 pb-2 font-medium">
              Status
            </th>
            <th scope="col" className="pr-4 pb-2 text-right font-medium">
              Events
            </th>
            <th scope="col" className="pr-4 pb-2 font-medium">
              Last received
            </th>
            <th scope="col" className="pb-2 font-medium">
              Registered
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {devices.map((device) => (
            <tr key={device.deviceId}>
              <th scope="row" className="py-2.5 pr-4 font-mono font-normal text-fg">
                {device.deviceId}
              </th>
              <td className="py-2.5 pr-4">
                <StatusBadge tone={device.status === 'active' ? 'success' : 'neutral'}>
                  {device.status === 'active' ? 'Active' : 'Revoked'}
                </StatusBadge>
              </td>
              <td className="py-2.5 pr-4 text-right tabular-nums text-fg">{device.eventCount}</td>
              <td className="py-2.5 pr-4 text-fg-muted">
                {device.lastReceivedAt === null ? (
                  'Never'
                ) : (
                  <time dateTime={device.lastReceivedAt}>
                    {formatDateTime(device.lastReceivedAt)}
                  </time>
                )}
              </td>
              <td className="py-2.5 text-fg-muted">
                <time dateTime={device.registeredAt}>{formatDateTime(device.registeredAt)}</time>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
