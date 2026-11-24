/** Default API location for the Vite dev server (`uv run debuglens-api`). */
export const DEFAULT_DEVELOPMENT_API_BASE_URL = 'http://127.0.0.1:8000'

export interface ApiConfig {
  /**
   * Prefix for API requests without a trailing slash. An empty string means
   * "same origin as the dashboard", the default for production builds.
   */
  readonly baseUrl: string
  /** Set when the configured value was rejected and the default was used. */
  readonly configurationWarning: string | null
}

function defaultBaseUrl(isDevelopment: boolean): string {
  return isDevelopment ? DEFAULT_DEVELOPMENT_API_BASE_URL : ''
}

function normalizeBaseUrl(value: string): string | null {
  if (value.startsWith('/') && !value.startsWith('//')) {
    return value.replace(/\/+$/, '')
  }
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if ((url.protocol !== 'http:' && url.protocol !== 'https:') || url.search || url.hash) {
    return null
  }
  return url.href.replace(/\/+$/, '')
}

/**
 * Resolve the API base URL from `VITE_DEBUGLENS_API_BASE_URL`.
 *
 * Accepts an absolute http(s) URL or a same-origin path prefix such as
 * `/debuglens`. Invalid values never break the dashboard: the default is used
 * and a warning is reported instead.
 */
export function resolveApiConfig(
  configured: string | undefined,
  isDevelopment: boolean,
): ApiConfig {
  const value = configured?.trim() ?? ''
  if (value === '') {
    return { baseUrl: defaultBaseUrl(isDevelopment), configurationWarning: null }
  }
  const baseUrl = normalizeBaseUrl(value)
  if (baseUrl === null) {
    return {
      baseUrl: defaultBaseUrl(isDevelopment),
      configurationWarning:
        `Ignoring invalid VITE_DEBUGLENS_API_BASE_URL "${value}": expected an absolute ` +
        'http(s) URL without query or fragment, or a path starting with "/".',
    }
  }
  return { baseUrl, configurationWarning: null }
}

export const apiConfig: ApiConfig = resolveApiConfig(
  import.meta.env.VITE_DEBUGLENS_API_BASE_URL,
  import.meta.env.DEV,
)

/** Build the absolute or same-origin URL of an API path such as `/api/v1/...`. */
export function apiUrl(path: string, config: ApiConfig = apiConfig): string {
  return `${config.baseUrl}${path}`
}
