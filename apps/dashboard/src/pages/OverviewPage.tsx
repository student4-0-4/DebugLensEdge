import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge, type StatusTone } from '../components/ui/StatusBadge'
import { ApiHealthPanel } from '../features/api-health/ApiHealthPanel'

type CapabilityStatus = 'available' | 'planned'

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
    name: 'Event contract v1.0',
    status: 'available',
    detail: 'Versioned schema for telemetry, log, and security events.',
  },
  {
    name: 'Python SDK',
    status: 'available',
    detail:
      'Build, validate, and redact events, and deliver them with retries, optionally keeping undelivered events in a file across restarts.',
  },
  {
    name: 'Event validation endpoint',
    status: 'available',
    detail: 'Checks one event against the contract without storing it.',
  },
  {
    name: 'Event ingestion',
    status: 'available',
    detail: 'Registered devices send event batches, stored once per event id.',
  },
  {
    name: 'Device registration',
    status: 'available',
    detail: 'Per-device tokens, managed with the debuglens-api devices command.',
  },
  {
    name: 'MQTT bridge',
    status: 'available',
    detail: 'Forwards events that devices publish to an MQTT broker.',
  },
  {
    name: 'OpenTelemetry log ingestion',
    status: 'available',
    detail:
      'Applications that log through OpenTelemetry send records over OTLP/HTTP with a device token.',
  },
  {
    name: 'Browsing devices and events',
    status: 'available',
    detail: 'For operators signed in with an operator token.',
  },
  {
    name: 'Event retention',
    status: 'available',
    detail: 'Expired events are deleted per kind, when configured.',
  },
  {
    name: 'PostgreSQL storage',
    status: 'available',
    detail: 'Optional: keeps all stored data in PostgreSQL instead of SQLite.',
  },
  {
    name: 'Detection rules',
    status: 'available',
    detail: 'Rule files on the API host turn stored events into findings, evaluated locally.',
  },
  {
    name: 'Statistical anomaly detection',
    status: 'available',
    detail:
      "Rule files can watch a telemetry metric against each device's own recent readings, and report deviations with their numbers.",
  },
  {
    name: 'Incident correlation',
    status: 'available',
    detail:
      'Findings grouped into incidents by device, time, and trace, with hypotheses that cite their evidence.',
  },
  {
    name: 'Incident Capsule',
    status: 'available',
    detail:
      'Exports an incident with its evidence, hypotheses, and an offline report as a ZIP file.',
  },
  {
    name: 'Optional AI analysis',
    status: 'available',
    detail:
      'Off by default: a local Ollama model or Claude summarizes an incident and ranks its hypotheses, citing evidence, after an operator reviews what is sent.',
  },
  {
    name: 'Integration status',
    status: 'available',
    detail:
      'The state of the database, ingestion, the SDK, the MQTT bridge, OpenTelemetry, and AI analysis, from checks and observed traffic.',
  },
  {
    name: 'Device simulator',
    status: 'available',
    detail:
      'Seeded simulated devices and an incident story for demonstrations and tests; their events are marked as simulated.',
  },
  {
    name: 'Operator roles and audit log',
    status: 'available',
    detail:
      'Viewers read; responders also export capsules and request AI analyses; admins also read the audit log of administration, deletions, and outflows.',
  },
]

const capabilityBadges: Record<
  CapabilityStatus,
  { readonly label: string; readonly tone: StatusTone }
> = {
  available: { label: 'Available', tone: 'success' },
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
          description="What this release provides. Whether data arrives is shown on the Integrations page."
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
