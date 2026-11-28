import { describe, expect, it } from 'vitest'

import { storedEvent } from '../../test/eventFixtures'
import { parseFindingDetail, parseFindingPage, parseRules } from '../operator-session/queryClient'
import type { AnomalyAssessment, AnomalyDetectorInfo } from '../operator-session/types'
import { assessmentFacts, describeDetector, formatMeasure } from './describeAnomaly'

const FINDING = {
  finding_id: '0194a1b2-0000-7000-8000-000000000001',
  kind: 'anomaly',
  rule_id: 'health.temperature-anomaly',
  title: 'Unusual temperature',
  severity: 'notice',
  device_id: 'node-1',
  first_seen_at: '2026-11-25T12:00:00Z',
  last_seen_at: '2026-11-25T12:00:00Z',
  event_count: 1,
  created_at: '2026-11-25T12:00:01Z',
  updated_at: '2026-11-25T12:00:01Z',
}

const ASSESSMENT = {
  method: 'mad',
  value: 29.5,
  unit: 'Cel',
  center: 21,
  scale: 0.22239,
  deviation: 8.5,
  score: 38.22,
  threshold: 3.5,
  samples: 20,
  direction: 'both',
  min_deviation: 2,
  explanation: 'The reading 29.5 Cel is 38.22 robust deviations above the median.',
}

const DETECTOR = {
  rule_id: 'health.temperature-anomaly',
  title: 'Unusual temperature',
  description: null,
  severity: 'notice',
  enabled: true,
  metric: 'temperature',
  unit: 'Cel',
  name: null,
  component: null,
  method: 'mad',
  baseline_samples: 60,
  min_samples: 20,
  threshold: 3.5,
  direction: 'both',
  min_deviation: 2,
  alpha: null,
  max_age_seconds: null,
  window_seconds: 900,
  source: 'anomalies.toml',
  readings: 21,
  finding_count: 1,
  last_finding_at: '2026-11-25T13:00:00Z',
}

describe('parsing anomaly findings', () => {
  it('reads the kind of a finding, and a missing kind as a rule finding', () => {
    const page = parseFindingPage({
      findings: [FINDING, { ...FINDING, kind: undefined }],
      next_cursor: null,
    })

    expect(page?.findings.map((finding) => finding.kind)).toEqual(['anomaly', 'rule'])
  })

  it('refuses an unknown kind', () => {
    expect(parseFindingPage({ findings: [{ ...FINDING, kind: 'ai' }], next_cursor: null })).toBe(
      null,
    )
  })

  it('reads the assessment of each evidence reading', () => {
    const detail = parseFindingDetail({
      ...FINDING,
      evidence: [
        { ...storedEvent(), anomaly: ASSESSMENT },
        { ...storedEvent(), anomaly: null },
      ],
    })

    expect(detail?.evidence[0]?.anomaly).toEqual({
      method: 'mad',
      value: 29.5,
      unit: 'Cel',
      center: 21,
      scale: 0.22239,
      deviation: 8.5,
      score: 38.22,
      threshold: 3.5,
      samples: 20,
      direction: 'both',
      minDeviation: 2,
      explanation: ASSESSMENT.explanation,
    })
    expect(detail?.evidence[1]?.anomaly).toBeNull()
  })

  it.each([
    { ...ASSESSMENT, method: 'zscore' },
    { ...ASSESSMENT, score: 'high' },
    { ...ASSESSMENT, samples: -1 },
    { ...ASSESSMENT, explanation: '' },
  ])('refuses an assessment outside the contract: %o', (anomaly) => {
    expect(parseFindingDetail({ ...FINDING, evidence: [{ ...storedEvent(), anomaly }] })).toBe(null)
  })

  it('reads the anomaly detectors, and none from an older API', () => {
    const list = parseRules({
      rules_configured: true,
      rules: [],
      hypothesis_rules: [],
      anomaly_detectors: [DETECTOR],
    })
    const older = parseRules({ rules_configured: true, rules: [], hypothesis_rules: [] })

    expect(list?.anomalyDetectors[0]).toMatchObject({
      ruleId: 'health.temperature-anomaly',
      method: 'mad',
      baselineSamples: 60,
      minSamples: 20,
      readings: 21,
      alpha: null,
    })
    expect(older?.anomalyDetectors).toEqual([])
  })

  it.each([
    { ...DETECTOR, method: 'zscore' },
    { ...DETECTOR, direction: 'up' },
    { ...DETECTOR, readings: 1.5 },
    { ...DETECTOR, alpha: 'small' },
  ])('refuses a detector outside the contract: %o', (detector) => {
    expect(
      parseRules({
        rules_configured: true,
        rules: [],
        hypothesis_rules: [],
        anomaly_detectors: [detector],
      }),
    ).toBeNull()
  })
})

function detector(overrides: Partial<AnomalyDetectorInfo> = {}): AnomalyDetectorInfo {
  return {
    ruleId: 'health.temperature-anomaly',
    title: 'Unusual temperature',
    description: null,
    severity: 'notice',
    enabled: true,
    metric: 'temperature',
    unit: 'Cel',
    name: null,
    component: null,
    method: 'mad',
    baselineSamples: 60,
    minSamples: 20,
    threshold: 3.5,
    direction: 'both',
    minDeviation: 2,
    alpha: null,
    maxAgeSeconds: null,
    windowSeconds: 900,
    source: 'anomalies.toml',
    readings: 0,
    findingCount: 0,
    lastFindingAt: null,
    ...overrides,
  }
}

describe('describing anomalies', () => {
  it('describes a robust detector', () => {
    expect(describeDetector(detector())).toBe(
      "Compares each temperature reading (Cel) with the median and robust deviation of the device's last 60 readings. " +
        'It needs 20 readings first (no verdict during the cold start); a reading more than 3.5 robust deviations above or below it and more than 2 Cel away is anomalous.',
    )
  })

  it('describes a weighted detector that watches one side', () => {
    const text = describeDetector(
      detector({
        metric: 'cpu.usage',
        unit: '%',
        method: 'ewma',
        alpha: 0.2,
        direction: 'above',
        minDeviation: 0,
        threshold: 4,
        maxAgeSeconds: 86400,
      }),
    )

    expect(text).toBe(
      "Compares each cpu.usage reading (%) with the exponentially weighted mean and weighted deviation of the device's last 60 readings, weighting each newer reading by 0.2. " +
        'It needs 20 readings first (no verdict during the cold start); a reading more than 4 weighted deviations above it is anomalous. ' +
        'Readings older than 86400 seconds leave the baseline.',
    )
  })

  it('lists the numbers of an assessment', () => {
    const assessment: AnomalyAssessment = {
      method: 'mad',
      value: 29.5,
      unit: 'Cel',
      center: 21,
      scale: 0.222390000001,
      deviation: 8.5,
      score: -38.2214,
      threshold: 3.5,
      samples: 20,
      direction: 'below',
      minDeviation: 2,
      explanation: 'x',
    }

    expect(assessmentFacts(assessment)).toEqual([
      { label: 'Reading', value: '29.5 Cel' },
      { label: 'Baseline median', value: '21 Cel' },
      { label: 'One robust deviation', value: '0.22239 Cel' },
      { label: 'Deviation', value: '8.5 Cel' },
      { label: 'Score', value: '38.2214 robust deviations' },
      { label: 'Threshold', value: '3.5 robust deviations, below' },
      { label: 'Baseline', value: '20 readings' },
    ])
    expect(assessmentFacts({ ...assessment, score: null })[4]?.value).toBe(
      'none (constant baseline)',
    )
  })

  it('formats measurements with at most six significant digits', () => {
    expect(formatMeasure(21.123456789, 'Cel')).toBe('21.1235 Cel')
    expect(formatMeasure(-0.000123)).toBe('-0.000123')
    expect(formatMeasure(1200)).toBe('1200')
  })
})
