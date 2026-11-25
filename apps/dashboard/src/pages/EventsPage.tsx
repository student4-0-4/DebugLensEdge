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
          The event contract v1.0 (<code>schemas/event-v1.schema.json</code>) is stable: the Python
          SDK builds and validates events, and the API checks a single event without storing it at{' '}
          <code>POST /api/v1/events/validate</code>. Collection arrives with ingestion in Phase 3.
        </p>
      </EmptyState>
    </>
  )
}
