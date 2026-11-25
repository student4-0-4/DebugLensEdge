import { Cpu } from 'lucide-react'

import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'

export function DevicesPage() {
  return (
    <>
      <PageHeader
        title="Devices"
        description="Inventory of the IoT devices that report evidence to this installation."
      />
      <EmptyState icon={Cpu} title="The device inventory cannot be shown here yet">
        <p>
          Devices are registered by an operator on the API host with{' '}
          <code>debuglens-api devices add &lt;device-id&gt;</code>, which prints the device&apos;s
          token once. <code>debuglens-api devices list</code> shows the registered devices and how
          many events each has sent.
        </p>
        <p>
          Showing devices in the dashboard requires operator sign-in, which is not implemented yet
          (see the project roadmap). This page therefore says nothing about whether devices are
          registered.
        </p>
      </EmptyState>
    </>
  )
}
