import { isRouteErrorResponse, Link, useRouteError } from 'react-router'

import { Button } from '../components/ui/Button'
import { buttonClassName } from '../components/ui/buttonStyles'
import { PageHeader } from '../components/ui/PageHeader'
import { cx } from '../lib/cx'

function describeError(error: unknown): string {
  if (isRouteErrorResponse(error)) {
    return `${error.status} ${error.statusText}`.trim()
  }
  if (error instanceof Error) {
    return error.message
  }
  return 'An unknown error occurred.'
}

interface RouteErrorPageProps {
  /** Rendered without the application shell (the shell itself failed). */
  readonly standalone?: boolean | undefined
}

/** Shown when a page throws while rendering. */
export function RouteErrorPage({ standalone = false }: RouteErrorPageProps) {
  const error = useRouteError()
  return (
    <div className={cx(standalone && 'mx-auto max-w-3xl px-4 py-12 sm:px-6')}>
      <PageHeader
        title="Something went wrong"
        description="This page failed to render. Other pages may still work."
      />
      <div role="alert" className="rounded-lg border border-critical/30 bg-critical/5 p-4">
        <p className="text-sm font-medium text-critical">Error details</p>
        <pre className="mt-2 font-mono text-xs break-words whitespace-pre-wrap text-fg-muted">
          {describeError(error)}
        </pre>
      </div>
      <div className="mt-6 flex flex-wrap gap-3">
        <Button
          variant="primary"
          onClick={() => {
            window.location.reload()
          }}
        >
          Reload page
        </Button>
        <Link to="/" className={buttonClassName('secondary')}>
          Go to the overview
        </Link>
      </div>
    </div>
  )
}
