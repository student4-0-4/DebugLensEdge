import { ListChecks } from 'lucide-react'

import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'

export function RulesPage() {
  return (
    <>
      <PageHeader
        title="Rules"
        description="Detection rules that turn collected events into findings."
      />
      <EmptyState icon={ListChecks} title="Detection rules are not available yet">
        <p>
          The rule engine is not implemented in this release, so no rules are loaded or evaluated.
        </p>
        <p>Rules are planned to run locally, without sending data to external services.</p>
      </EmptyState>
    </>
  )
}
