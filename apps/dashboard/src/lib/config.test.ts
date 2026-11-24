import { describe, expect, it } from 'vitest'

import { apiUrl, DEFAULT_DEVELOPMENT_API_BASE_URL, resolveApiConfig } from './config'

describe('resolveApiConfig', () => {
  it('defaults to the local API for the development server', () => {
    expect(resolveApiConfig(undefined, true)).toEqual({
      baseUrl: DEFAULT_DEVELOPMENT_API_BASE_URL,
      configurationWarning: null,
    })
    expect(DEFAULT_DEVELOPMENT_API_BASE_URL).toBe('http://127.0.0.1:8000')
  })

  it('defaults to the same origin for production builds', () => {
    expect(resolveApiConfig(undefined, false)).toEqual({ baseUrl: '', configurationWarning: null })
  })

  it('treats a blank value as unset', () => {
    expect(resolveApiConfig('   ', false)).toEqual({ baseUrl: '', configurationWarning: null })
  })

  it.each([
    ['https://debuglens.example/', 'https://debuglens.example'],
    ['http://192.168.1.20:8000', 'http://192.168.1.20:8000'],
    ['https://example.com/debuglens/', 'https://example.com/debuglens'],
    ['/debuglens/', '/debuglens'],
  ])('accepts %s', (value, expected) => {
    expect(resolveApiConfig(value, false)).toEqual({
      baseUrl: expected,
      configurationWarning: null,
    })
  })

  it.each([
    'ftp://example.com',
    'not a url',
    'http://example.com/?debug=1',
    'http://example.com/#section',
    '//example.com',
    'javascript:alert(1)',
  ])('rejects %s and falls back to the default', (value) => {
    const config = resolveApiConfig(value, true)

    expect(config.baseUrl).toBe(DEFAULT_DEVELOPMENT_API_BASE_URL)
    expect(config.configurationWarning).toContain(value)
  })
})

describe('apiUrl', () => {
  it('prefixes paths with the configured base URL', () => {
    const config = { baseUrl: 'http://127.0.0.1:8000', configurationWarning: null }

    expect(apiUrl('/api/v1/health/live', config)).toBe('http://127.0.0.1:8000/api/v1/health/live')
  })

  it('produces same-origin paths without a base URL', () => {
    expect(apiUrl('/api/v1/health/live', { baseUrl: '', configurationWarning: null })).toBe(
      '/api/v1/health/live',
    )
  })
})
