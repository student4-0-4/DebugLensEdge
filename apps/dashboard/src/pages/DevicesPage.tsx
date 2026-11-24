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
      <EmptyState icon={Cpu} title="Device inventory is not available yet">
        <p>
          Device registration and telemetry ingestion are not implemented in this release, so no
          device can report to this installation yet.
        </p>
        <p>Devices will be listed here once ingestion is available (see the project roadmap).</p>
      </EmptyState>
    </>
  )
}
