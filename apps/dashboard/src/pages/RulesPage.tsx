import { RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { Button } from '../components/ui/Button'
import { LoadingState } from '../components/ui/LoadingState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { StatusBadge } from '../components/ui/StatusBadge'
import { severityTone } from '../features/operator-session/eventSummary'
import { parseRules, RULES_PATH } from '../features/operator-session/queryClient'
import { RequireOperator } from '../features/operator-session/RequireOperator'
import { describeDetector } from '../features/anomalies/describeAnomaly'
import type {
  AnomalyDetectorInfo,
  HypothesisRuleInfo,
  RuleInfo,
  RuleList,
} from '../features/operator-session/types'
import { useOperatorRequest } from '../features/operator-session/useOperatorRequest'
import {
  describeCondition,
  describeRelation,
  describeTrigger,
} from '../features/rules/describeRule'
import { formatDateTime } from '../lib/format'

export function RulesPage() {
  return (
    <>
      <PageHeader
        title="Rules"
        description="Detection rules and anomaly detectors that turn stored events into findings. They are loaded from rule files on the API host and evaluated locally."
      />
      <RequireOperator what="rules">
        <RuleCatalog />
      </RequireOperator>
    </>
  )
}

function RuleCatalog() {
  const [reloadKey, setReloadKey] = useState(0)
  const request = useOperatorRequest(RULES_PATH, parseRules, reloadKey)

  return (
    <Panel
      title="Loaded rules"
      description="Rules change when the rule files on the API host change and the API restarts."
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
      {request.status === 'loading' ? <LoadingState label="Loading rules…" /> : null}
      {request.status === 'failed' ? (
        <p role="alert" className="text-sm text-critical">
          The rules could not be loaded. {request.reason}
        </p>
      ) : null}
      {request.status === 'ready' ? <RuleCards list={request.data} /> : null}
    </Panel>
  )
}

function RuleCards({ list }: { readonly list: RuleList }) {
  if (!list.configured) {
    return (
      <div className="space-y-2 text-sm text-fg-muted">
        <p>No rules are evaluated: the API host has no rules directory configured.</p>
        <p>
          Rules are TOML files in the directory named by <code>DEBUGLENS_API_RULES_DIR</code>. The
          repository&apos;s <code>examples/rules</code> directory holds examples. Check rule files
          with <code>debuglens-api rules check</code>, then restart the API.
        </p>
      </div>
    )
  }
  if (list.rules.length === 0 && list.anomalyDetectors.length === 0) {
    return (
      <p className="text-sm text-fg-muted">
        The rules directory holds no rule files, so no rules are evaluated.
      </p>
    )
  }
  const enabled = list.rules.filter((rule) => rule.enabled).length
  const titles = new Map(
    [...list.rules, ...list.anomalyDetectors].map((rule) => [rule.ruleId, rule.title]),
  )
  return (
    <div className="space-y-3">
      {list.rules.length === 0 ? null : (
        <>
          <p className="text-xs text-fg-subtle">
            {list.rules.length === 1 ? 'One rule' : `${String(list.rules.length)} rules`},{' '}
            {enabled === list.rules.length ? 'all enabled' : `${String(enabled)} enabled`}.
          </p>
          <ul className="space-y-3" aria-label="Detection rules">
            {list.rules.map((rule) => (
              <RuleCard key={rule.ruleId} rule={rule} />
            ))}
          </ul>
        </>
      )}
      {list.anomalyDetectors.length === 0 ? null : (
        <>
          <h3 className="pt-3 text-sm font-semibold text-fg">Anomaly detectors</h3>
          <p className="text-sm text-fg-muted">
            Statistical detectors: each compares a device&apos;s telemetry readings with that
            device&apos;s own recent readings. Their findings are deviations to examine, never more
            severe than warning, and never security detections on their own.
          </p>
          <ul className="space-y-3" aria-label="Anomaly detectors">
            {list.anomalyDetectors.map((detector) => (
              <DetectorCard key={detector.ruleId} detector={detector} />
            ))}
          </ul>
        </>
      )}
      {list.hypothesisRules.length === 0 ? null : (
        <>
          <h3 className="pt-3 text-sm font-semibold text-fg">Hypothesis rules</h3>
          <p className="text-sm text-fg-muted">
            Declared relations between rules: when an incident holds findings of both rules in this
            order, the relation becomes a root-cause hypothesis of the incident.
          </p>
          <ul className="space-y-3" aria-label="Hypothesis rules">
            {list.hypothesisRules.map((relation) => (
              <HypothesisRuleCard key={relation.ruleId} relation={relation} titles={titles} />
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

function DetectorCard({ detector }: { readonly detector: AnomalyDetectorInfo }) {
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={severityTone[detector.severity]}>{detector.severity}</StatusBadge>
        <h4 className="text-sm font-semibold text-fg">{detector.title}</h4>
        <StatusBadge tone={detector.enabled ? 'success' : 'neutral'}>
          {detector.enabled ? 'Enabled' : 'Disabled'}
        </StatusBadge>
        <span className="ml-auto font-mono text-xs text-fg-subtle">{detector.ruleId}</span>
      </div>
      {detector.description === null ? null : (
        <p className="mt-2 text-sm whitespace-pre-line text-fg-muted">{detector.description}</p>
      )}
      <p className="mt-2 text-sm text-fg-muted">{describeDetector(detector)}</p>
      <p className="mt-2 text-xs text-fg-subtle">
        From <span className="font-mono">{detector.source}</span>.{' '}
        {detector.readings === 1
          ? 'One reading recorded'
          : `${String(detector.readings)} readings recorded`}
        .{' '}
        {detector.findingCount === 0 ? (
          'No findings yet.'
        ) : (
          <>
            <Link
              to={`/findings?rule_id=${encodeURIComponent(detector.ruleId)}`}
              className="text-accent underline-offset-2 hover:underline"
            >
              {detector.findingCount === 1
                ? 'One finding'
                : `${String(detector.findingCount)} findings`}
            </Link>
            .
          </>
        )}
      </p>
    </li>
  )
}

interface HypothesisRuleCardProps {
  readonly relation: HypothesisRuleInfo
  readonly titles: ReadonlyMap<string, string>
}

function HypothesisRuleCard({ relation, titles }: HypothesisRuleCardProps) {
  const cause = titles.get(relation.causeRuleId) ?? relation.causeRuleId
  const effect = titles.get(relation.effectRuleId) ?? relation.effectRuleId
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <h4 className="text-sm font-semibold text-fg">{relation.title}</h4>
        <span className="ml-auto font-mono text-xs text-fg-subtle">{relation.ruleId}</span>
      </div>
      {relation.description === null ? null : (
        <p className="mt-2 text-sm whitespace-pre-line text-fg-muted">{relation.description}</p>
      )}
      <p className="mt-2 text-sm text-fg-muted">
        {describeRelation({ ...relation, cause, effect })}
      </p>
      <p className="mt-2 text-xs text-fg-subtle">
        From <span className="font-mono">{relation.source}</span>.
      </p>
    </li>
  )
}

function RuleCard({ rule }: { readonly rule: RuleInfo }) {
  return (
    <li className="rounded-lg border border-line bg-surface-raised/40 p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={severityTone[rule.severity]}>{rule.severity}</StatusBadge>
        <h3 className="text-sm font-semibold text-fg">{rule.title}</h3>
        <StatusBadge tone={rule.enabled ? 'success' : 'neutral'}>
          {rule.enabled ? 'Enabled' : 'Disabled'}
        </StatusBadge>
        <span className="ml-auto font-mono text-xs text-fg-subtle">{rule.ruleId}</span>
      </div>
      {rule.description === null ? null : (
        <p className="mt-2 text-sm whitespace-pre-line text-fg-muted">{rule.description}</p>
      )}
      <p className="mt-3 text-xs font-medium tracking-wider text-fg-subtle uppercase">
        Matches events where
      </p>
      <ul
        className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-fg-muted"
        aria-label={`Conditions of ${rule.title}`}
      >
        {rule.conditions.map((condition, index) => (
          <li key={`${condition.field}:${condition.operator}:${String(index)}`}>
            {describeCondition(condition)}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-sm text-fg-muted">{describeTrigger(rule)}</p>
      <p className="mt-2 text-xs text-fg-subtle">
        From <span className="font-mono">{rule.source}</span>.{' '}
        {rule.findingCount === 0 ? (
          'No findings yet.'
        ) : (
          <>
            <Link
              to={`/findings?rule_id=${encodeURIComponent(rule.ruleId)}`}
              className="text-accent underline-offset-2 hover:underline"
            >
              {rule.findingCount === 1 ? 'One finding' : `${String(rule.findingCount)} findings`}
            </Link>
            {rule.lastFindingAt === null ? null : (
              <>
                , latest change{' '}
                <time dateTime={rule.lastFindingAt}>{formatDateTime(rule.lastFindingAt)}</time>
              </>
            )}
            .
          </>
        )}
      </p>
    </li>
  )
}
