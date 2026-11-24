import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge, type StatusTone } from '../components/ui/StatusBadge'
import { ApiHealthPanel } from '../features/api-health/ApiHealthPanel'

type CapabilityStatus = 'available' | 'draft' | 'planned'

interface Capability {
  readonly name: string
  readonly status: CapabilityStatus
  readonly detail: string
}

/** What this release can do. Keep in sync with README.md "Current status". */
const capabilities: readonly Capability[] = [
  {
    name: 'API health monitoring',
    status: 'available',
    detail: 'Live liveness probe of the DebugLens API.',
  },
  {
    name: 'Python SDK foundation',
    status: 'available',
    detail: 'Installable, typed, dependency-free package.',
  },
  {
    name: 'Event contract v1',
    status: 'draft',
    detail: 'Documented JSON Schema, finalized in Phase 2.',
  },
  {
    name: 'Telemetry and log ingestion',
    status: 'planned',
    detail: 'Collect evidence from devices and applications.',
  },
  {
    name: 'Detection rules',
    status: 'planned',
    detail: 'Locally evaluated rules that turn events into findings.',
  },
  {
    name: 'Incident correlation',
    status: 'planned',
    detail: 'Evidence-backed incident hypotheses.',
  },
]

const capabilityBadges: Record<
  CapabilityStatus,
  { readonly label: string; readonly tone: StatusTone }
> = {
  available: { label: 'Available', tone: 'success' },
  draft: { label: 'Draft', tone: 'info' },
  planned: { label: 'Planned', tone: 'neutral' },
}

export function OverviewPage() {
  return (
    <>
      <PageHeader
        title="Overview"
        description="State of this DebugLens Edge installation. Only live information is shown; capabilities that do not exist yet are labeled as planned."
      />
      <div className="grid gap-6 xl:grid-cols-5">
        <ApiHealthPanel className="xl:col-span-3" />
        <Panel
          title="Release capabilities"
          description="What this release (Phase 1: foundation) provides."
          className="xl:col-span-2"
        >
          <ul className="divide-y divide-line">
            {capabilities.map((capability) => {
              const badge = capabilityBadges[capability.status]
              return (
                <li
                  key={capability.name}
                  className="flex items-start justify-between gap-4 py-3 first:pt-0 last:pb-0"
                >
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-fg">{capability.name}</p>
                    <p className="mt-0.5 text-xs text-fg-subtle">{capability.detail}</p>
                  </div>
                  <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>
                </li>
              )
            })}
          </ul>
        </Panel>
      </div>
    </>
  )
}
