interface ImportMetaEnv {
  /**
   * Base URL of the DebugLens API, read at dev-server start and build time.
   * See `.env.example` in the repository root.
   */
  readonly VITE_DEBUGLENS_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

/** Dashboard version from package.json, injected by Vite at build time. */
declare const __DASHBOARD_VERSION__: string
