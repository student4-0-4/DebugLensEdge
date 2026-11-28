import { describe, expect, it } from 'vitest'

import { storedEvent } from '../../test/eventFixtures'
import {
  findingPath,
  findingsPath,
  parseFindingDetail,
  parseFindingPage,
  parseRules,
} from './queryClient'

const RULE = {
  rule_id: 'auth.repeated-failures',
  title: 'Repeated authentication failures',
  description: null,
  severity: 'warning',
  enabled: true,
  threshold: 5,
  window_seconds: 300,
  source: 'authentication.toml',
  conditions: [
    { field: 'kind', operator: 'equals', value: 'security' },
    { field: 'action', operator: 'one_of', value: ['login', 'sudo'] },
    { field: 'value', operator: 'above', value: 85 },
  ],
  finding_count: 2,
  last_finding_at: '2026-11-25T13:00:00Z',
}

const RELATION = {
  rule_id: 'heat-causes-errors',
  title: 'Overheating may cause application errors',
  description: null,
  cause_rule_id: 'health.overheating',
  effect_rule_id: 'health.error-burst',
  max_delay_seconds: 1800,
  same_device: true,
  source: 'hypotheses.toml',
}

const FINDING = {
  finding_id: '0194a1b2-0000-7000-8000-000000000001',
  rule_id: 'auth.repeated-failures',
  title: 'Repeated authentication failures',
  severity: 'warning',
  device_id: 'gateway-01',
  first_seen_at: '2026-11-25T12:00:00Z',
  last_seen_at: '2026-11-25T12:02:00Z',
  event_count: 5,
  created_at: '2026-11-25T12:02:01Z',
  updated_at: '2026-11-25T12:02:01Z',
}

describe('parseRules', () => {
  it('reads the rules and whether a rules directory is configured', () => {
    const list = parseRules({ rules_configured: true, rules: [RULE], hypothesis_rules: [] })

    expect(list?.configured).toBe(true)
    expect(list?.rules).toEqual([
      {
        ruleId: 'auth.repeated-failures',
        title: 'Repeated authentication failures',
        description: null,
        severity: 'warning',
        enabled: true,
        threshold: 5,
        windowSeconds: 300,
        source: 'authentication.toml',
        conditions: RULE.conditions,
        findingCount: 2,
        lastFindingAt: '2026-11-25T13:00:00Z',
      },
    ])
    expect(parseRules({ rules_configured: false, rules: [], hypothesis_rules: [] })).toEqual({
      configured: false,
      rules: [],
      hypothesisRules: [],
      anomalyDetectors: [],
    })
  })

  it('reads the hypothesis rules', () => {
    const list = parseRules({ rules_configured: true, rules: [RULE], hypothesis_rules: [RELATION] })

    expect(list?.hypothesisRules).toEqual([
      {
        ruleId: 'heat-causes-errors',
        title: 'Overheating may cause application errors',
        description: null,
        causeRuleId: 'health.overheating',
        effectRuleId: 'health.error-burst',
        maxDelaySeconds: 1800,
        sameDevice: true,
        source: 'hypotheses.toml',
      },
    ])
  })

  it.each([
    { rules: [], hypothesis_rules: [] },
    { rules_configured: 'yes', rules: [], hypothesis_rules: [] },
    { rules_configured: true, rules: [] },
    { rules_configured: true, rules: [{ ...RULE, severity: 'fatal' }], hypothesis_rules: [] },
    { rules_configured: true, rules: [{ ...RULE, threshold: -1 }], hypothesis_rules: [] },
    {
      rules_configured: true,
      rules: [{ ...RULE, conditions: [{ field: 'kind', operator: 'like', value: 'x' }] }],
      hypothesis_rules: [],
    },
    {
      rules_configured: true,
      rules: [{ ...RULE, conditions: [{ field: 'kind', operator: 'equals', value: { x: 1 } }] }],
      hypothesis_rules: [],
    },
    { rules_configured: true, rules: [], hypothesis_rules: [{ ...RELATION, same_device: 'yes' }] },
    { rules_configured: true, rules: [], hypothesis_rules: [{ ...RELATION, cause_rule_id: '' }] },
  ])('refuses a payload outside the contract: %o', (payload) => {
    expect(parseRules(payload)).toBeNull()
  })
})

describe('parseFindingPage', () => {
  it('reads findings and the next cursor', () => {
    const page = parseFindingPage({ findings: [FINDING], next_cursor: 'next' })

    expect(page?.nextCursor).toBe('next')
    expect(page?.findings[0]).toMatchObject({
      findingId: FINDING.finding_id,
      deviceId: 'gateway-01',
      eventCount: 5,
      firstSeenAt: '2026-11-25T12:00:00Z',
    })
  })

  it.each([
    { findings: 'none', next_cursor: null },
    { findings: [{ ...FINDING, event_count: '5' }], next_cursor: null },
    { findings: [{ ...FINDING, severity: 'fatal' }], next_cursor: null },
    { findings: [], next_cursor: 7 },
  ])('refuses a payload outside the contract: %o', (payload) => {
    expect(parseFindingPage(payload)).toBeNull()
  })
})

describe('parseFindingDetail', () => {
  it('reads a finding with its evidence', () => {
    const detail = parseFindingDetail({ ...FINDING, evidence: [storedEvent()] })

    expect(detail?.findingId).toBe(FINDING.finding_id)
    expect(detail?.evidence).toHaveLength(1)
    expect(detail?.evidence[0]?.summary).toBe('temperature = 21.5 Cel')
  })

  it('refuses evidence outside the contract', () => {
    expect(parseFindingDetail({ ...FINDING, evidence: [{ received_at: 'x' }] })).toBeNull()
    expect(parseFindingDetail(FINDING)).toBeNull()
  })
})

describe('paths', () => {
  it('builds the query of a findings page', () => {
    expect(findingsPath({ ruleId: 'a.rule', deviceId: 'node 1', minSeverity: 'error' }, 'c1')).toBe(
      '/api/v1/findings?rule_id=a.rule&device_id=node+1&min_severity=error&limit=50&cursor=c1',
    )
    expect(findingsPath({})).toBe('/api/v1/findings?limit=50')
  })

  it('escapes a finding id in its path', () => {
    expect(findingPath('a/b?c')).toBe('/api/v1/findings/a%2Fb%3Fc')
  })
})
