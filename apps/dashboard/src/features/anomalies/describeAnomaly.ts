import type {
  AnomalyAssessment,
  AnomalyDetectorInfo,
  AnomalyDirection,
  AnomalyMethod,
} from '../operator-session/types'

const CENTER_NAMES: Record<AnomalyMethod, string> = {
  mad: 'median',
  ewma: 'exponentially weighted mean',
}

const SCALE_NAMES: Record<AnomalyMethod, string> = {
  mad: 'robust deviation',
  ewma: 'weighted deviation',
}

const SIDES: Record<AnomalyDirection, string> = {
  above: 'above',
  below: 'below',
  both: 'above or below',
}

/** A number as the dashboard shows measurements: at most six significant digits. */
export function formatMeasure(value: number, unit: string | null = null): string {
  const shown = String(Number(value.toPrecision(6)))
  return unit === null ? shown : `${shown} ${unit}`
}

function plural(count: number, noun: string): string {
  return `${String(count)} ${noun}${count === 1 ? '' : 's'}`
}

/** What a detector watches and when it reports a reading, in one sentence. */
export function describeDetector(detector: AnomalyDetectorInfo): string {
  const unit = detector.unit === null ? '' : ` (${detector.unit})`
  const baseline =
    `${CENTER_NAMES[detector.method]} and ${SCALE_NAMES[detector.method]} of the device's ` +
    `last ${plural(detector.baselineSamples, 'reading')}`
  const smoothing =
    detector.method === 'ewma' && detector.alpha !== null
      ? `, weighting each newer reading by ${formatMeasure(detector.alpha)}`
      : ''
  const minimum =
    detector.minDeviation > 0
      ? ` and more than ${formatMeasure(detector.minDeviation, detector.unit)} away`
      : ''
  const age =
    detector.maxAgeSeconds === null
      ? ''
      : ` Readings older than ${plural(detector.maxAgeSeconds, 'second')} leave the baseline.`
  return (
    `Compares each ${detector.metric} reading${unit} with the ${baseline}${smoothing}. ` +
    `It needs ${plural(detector.minSamples, 'reading')} first (no verdict during the cold ` +
    `start); a reading more than ${formatMeasure(detector.threshold)} ` +
    `${SCALE_NAMES[detector.method]}s ${SIDES[detector.direction]} it${minimum} is anomalous.` +
    age
  )
}

/** The labelled numbers of an assessment, for a definition list. */
export function assessmentFacts(
  assessment: AnomalyAssessment,
): readonly { readonly label: string; readonly value: string }[] {
  const center = CENTER_NAMES[assessment.method]
  const scale = SCALE_NAMES[assessment.method]
  return [
    { label: 'Reading', value: formatMeasure(assessment.value, assessment.unit) },
    {
      label: `Baseline ${center}`,
      value: formatMeasure(assessment.center, assessment.unit),
    },
    {
      label: `One ${scale}`,
      value: formatMeasure(assessment.scale, assessment.unit),
    },
    {
      label: 'Deviation',
      value: formatMeasure(assessment.deviation, assessment.unit),
    },
    {
      label: 'Score',
      value:
        assessment.score === null
          ? 'none (constant baseline)'
          : `${formatMeasure(Math.abs(assessment.score))} ${scale}s`,
    },
    {
      label: 'Threshold',
      value: `${formatMeasure(assessment.threshold)} ${scale}s, ${SIDES[assessment.direction]}`,
    },
    { label: 'Baseline', value: plural(assessment.samples, 'reading') },
  ]
}
