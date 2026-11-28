import { describe, expect, it } from 'vitest'

import { authorizationOf, jsonResponse, stubFetch, unreachableFetch } from '../../test/fetchStubs'
import { TEST_OPERATOR_TOKEN } from '../../test/renderApp'
import {
  analysisPath,
  analysisRequestPath,
  incidentAnalysesPath,
  parseAiProvider,
  parseAnalysis,
  parseAnalysisDetail,
  parseAnalysisList,
  parseAnalysisPreview,
  postJson,
} from './queryClient'

const CONFIG = { baseUrl: 'http://api.test', configurationWarning: null }
const INCIDENT_ID = '0194a1b2-0000-7000-8000-000000000001'

const ANALYSIS = {
  analysis_id: '0194a1b2-0000-7000-8000-00000000a001',
  incident_id: INCIDENT_ID,
  ai_generated: true,
  status: 'pending',
  provider: 'ollama',
  location: 'local',
  model: 'llama3.2',
  answered_by: null,
  requested_by: 'alice',
  requested_at: '2026-11-27T12:02:00Z',
  incident_updated_at: '2026-11-27T12:01:01Z',
  started_at: null,
  completed_at: null,
  request_sha256: 'a'.repeat(64),
  request_bytes: 2048,
  summary: [],
  ranking: [],
  rejected: [],
  cited_findings: [],
  cited_events: [],
  error: null,
}

function post(respond: () => Response) {
  const fetchFn = stubFetch(respond)
  const result = postJson(
    incidentAnalysesPath(INCIDENT_ID),
    { request_sha256: 'a'.repeat(64) },
    parseAnalysis,
    { token: TEST_OPERATOR_TOKEN, fetchFn, config: CONFIG },
  )
  return { fetchFn, result }
}

describe('AI analysis paths', () => {
  it('address the incident and the analysis', () => {
    expect(analysisRequestPath(INCIDENT_ID)).toBe(
      `/api/v1/incidents/${INCIDENT_ID}/analysis-request`,
    )
    expect(incidentAnalysesPath(INCIDENT_ID)).toBe(`/api/v1/incidents/${INCIDENT_ID}/analyses`)
    expect(analysisPath('a/b')).toBe('/api/v1/analyses/a%2Fb')
  })
})

describe('postJson', () => {
  it('posts JSON with the operator token, without cookies', async () => {
    const { fetchFn, result } = post(() => jsonResponse(ANALYSIS, 202))

    expect(await result).toEqual({ kind: 'ok', data: parseAnalysis(ANALYSIS) })
    const [url, init] = fetchFn.mock.calls[0] ?? []
    expect(url).toBe(`http://api.test/api/v1/incidents/${INCIDENT_ID}/analyses`)
    expect(init?.method).toBe('POST')
    expect(init?.body).toBe(JSON.stringify({ request_sha256: 'a'.repeat(64) }))
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json')
    expect(authorizationOf(init)).toBe(`Bearer ${TEST_OPERATOR_TOKEN}`)
    expect(init?.credentials).toBe('omit')
  })

  it('returns refusals with the problem details', async () => {
    const { result } = post(() =>
      jsonResponse(
        { status: 409, detail: 'The incident changed.', reason: 'request_changed' },
        409,
      ),
    )

    expect(await result).toEqual({
      kind: 'refused',
      status: 409,
      detail: 'The incident changed.',
      reason: 'request_changed',
    })
  })

  it('keeps the status of a refusal without problem details', async () => {
    const { result } = post(() => new Response('busy', { status: 429 }))

    expect(await result).toEqual({ kind: 'refused', status: 429, detail: null, reason: null })
  })

  it.each([
    [() => jsonResponse({ status: 401 }, 401), { kind: 'unauthorized' }],
    [
      () => jsonResponse({ status: 503 }, 503),
      { kind: 'failed', reason: 'The API responded with HTTP 503.' },
    ],
    [
      () => jsonResponse({ unexpected: true }, 202),
      { kind: 'failed', reason: 'The response does not match the DebugLens API contract.' },
    ],
  ])('reports other outcomes', async (respond, expected) => {
    const { result } = post(respond)

    expect(await result).toEqual(expected)
  })

  it('reports an unreachable API', async () => {
    const result = await postJson('/api/v1/x', {}, parseAnalysis, {
      token: TEST_OPERATOR_TOKEN,
      fetchFn: unreachableFetch(),
      config: CONFIG,
    })

    expect(result).toEqual({
      kind: 'failed',
      reason: 'The API could not be reached (network error or blocked by CORS).',
    })
  })
})

describe('AI analysis payloads', () => {
  it('parse the provider', () => {
    expect(
      parseAiProvider({ enabled: false, provider: null, location: null, model: null, url: null }),
    ).toEqual({ enabled: false, provider: null, location: null, model: null, url: null })
    expect(
      parseAiProvider({ enabled: true, provider: 'x', location: 'moon', model: 'm', url: 'u' }),
    ).toBeNull()
  })

  it('accept only analyses marked as AI-generated', () => {
    expect(parseAnalysis(ANALYSIS)?.status).toBe('pending')
    expect(parseAnalysis({ ...ANALYSIS, ai_generated: false })).toBeNull()
    expect(parseAnalysis({ ...ANALYSIS, status: 'done' })).toBeNull()
    expect(parseAnalysis({ ...ANALYSIS, summary: [{ text: 'x' }] })).toBeNull()
    expect(parseAnalysisList({ analyses: [ANALYSIS] })).toHaveLength(1)
    expect(parseAnalysisList({ analyses: [{}] })).toBeNull()
  })

  it('parse the details of an analysis, also without an answer', () => {
    const detail = parseAnalysisDetail({
      ...ANALYSIS,
      request: { url: 'http://127.0.0.1:11434/api/chat', body: { model: 'llama3.2' } },
      labels: {},
      output: null,
    })

    expect(detail?.request).toEqual({
      url: 'http://127.0.0.1:11434/api/chat',
      body: { model: 'llama3.2' },
    })
    expect(detail?.output).toBeNull()
    expect(parseAnalysisDetail({ ...ANALYSIS, output: '' })).toBeNull() // no request
  })

  it('parse the preview of a request', () => {
    const preview = {
      incident_id: INCIDENT_ID,
      incident_updated_at: '2026-11-27T12:01:01Z',
      provider: 'ollama',
      location: 'local',
      model: 'llama3.2',
      url: 'http://127.0.0.1:11434/api/chat',
      headers: { 'Content-Type': 'application/json' },
      body: {},
      brief: {},
      sha256: 'a'.repeat(64),
      bytes: 10,
      counts: { findings: 1, hypotheses: 0, events: 2, omitted_findings: 0, omitted_events: 3 },
    }

    expect(parseAnalysisPreview(preview)?.counts).toEqual({
      findings: 1,
      hypotheses: 0,
      events: 2,
      omittedFindings: 0,
      omittedEvents: 3,
    })
    expect(parseAnalysisPreview({ ...preview, headers: { x: 1 } })).toBeNull()
    expect(parseAnalysisPreview({ ...preview, counts: {} })).toBeNull()
  })
})
