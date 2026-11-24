import { useEffect } from 'react'

export const APPLICATION_NAME = 'DebugLens Edge'

/** Keep `document.title` in sync with the current page. */
export function useDocumentTitle(pageTitle: string): void {
  useEffect(() => {
    document.title = `${pageTitle} · ${APPLICATION_NAME}`
  }, [pageTitle])
}
