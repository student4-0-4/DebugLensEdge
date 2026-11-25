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
      <EmptyState icon={Activity} title="Stored events cannot be browsed here yet">
        <p>
          Registered devices send events to <code>POST /api/v1/events</code>, which validates them
          against the event contract v1.0 and stores them on this installation. The Python SDK
          delivers events with retries and redacts secrets before sending them.
        </p>
        <p>
          Browsing stored events requires a query API and operator sign-in, which are not
          implemented yet (see the project roadmap). An empty page does not mean that no events were
          received.
        </p>
      </EmptyState>
    </>
  )
}
