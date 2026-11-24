import { Activity } from 'lucide-react'

import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'

export function EventsPage() {
  return (
    <>
      <PageHeader
        title="Events"
        description="Telemetry, application logs, and security events collected from devices."
      />
      <EmptyState icon={Activity} title="Event collection is not available yet">
        <p>
          Event ingestion is not implemented in this release, so no events are collected or stored.
        </p>
        <p>
          The versioned event contract is published as a draft in{' '}
          <code>schemas/event-v1.schema.json</code> and will be finalized with the core event model
          in Phase 2.
        </p>
      </EmptyState>
    </>
  )
}
