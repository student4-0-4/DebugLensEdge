import type { AnomalyAssessment } from '../operator-session/types'
import { assessmentFacts } from './describeAnomaly'

/** Why a reading is anomalous: the API's explanation and the numbers behind it. */
export function AnomalyAssessmentView({ assessment }: { readonly assessment: AnomalyAssessment }) {
  return (
    <div className="mt-2 rounded-md border border-line bg-surface-sunken/60 p-3">
      <p className="text-sm text-fg">{assessment.explanation}</p>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-xs">
        {assessmentFacts(assessment).map((fact) => (
          <div key={fact.label} className="contents">
            <dt className="text-fg-subtle">{fact.label}</dt>
            <dd className="font-mono text-fg-muted">{fact.value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-xs text-fg-subtle">
        A statistical deviation from this device&apos;s own recent readings: evidence to examine,
        not a security detection on its own.
      </p>
    </div>
  )
}
