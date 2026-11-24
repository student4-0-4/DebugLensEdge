import { ShieldAlert } from 'lucide-react'

import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'

export function IncidentsPage() {
  return (
    <>
      <PageHeader
        title="Incidents"
        description="Evidence-backed incident hypotheses produced by correlating telemetry, logs, and security events."
      />
      <EmptyState icon={ShieldAlert} title="Incident analysis is not active">
        <p>
          No analysis runs in this release. The absence of incidents here does{' '}
          <strong className="font-semibold text-fg">not</strong> mean that your devices are healthy
          or secure.
        </p>
        <p>
          Correlation and incident hypotheses are planned for a later phase. Every hypothesis will
          cite the evidence it is based on.
        </p>
      </EmptyState>
    </>
  )
}
