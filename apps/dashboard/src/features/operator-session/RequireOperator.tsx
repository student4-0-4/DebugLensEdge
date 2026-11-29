import { LogIn } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link, useLocation } from 'react-router'

import { buttonClassName } from '../../components/ui/buttonStyles'
import { EmptyState } from '../../components/ui/EmptyState'
import { useOperatorSession } from './operatorSessionContext'

interface RequireOperatorProps {
  /** What the page shows, for example "devices". */
  readonly what: string
  /** Who may see it; by default "Stored <what> are shown to operators only." */
  readonly explanation?: string | undefined
  readonly children: ReactNode
}

/** Renders `children` for a signed-in operator, and a sign-in prompt for everyone else. */
export function RequireOperator({ what, explanation, children }: RequireOperatorProps) {
  const { session, expired } = useOperatorSession()
  const location = useLocation()

  if (session !== null) {
    return children
  }
  return (
    <EmptyState icon={LogIn} title={`Sign in to see ${what}`}>
      {expired ? (
        <p role="alert" className="text-warning">
          You were signed out: the API no longer accepts your operator token. It may have been
          rotated or revoked.
        </p>
      ) : null}
      <p>
        {explanation ?? `Stored ${what} are shown to operators only.`} Ask for an operator token,
        issued on the API host with <code>debuglens-api operators add &lt;name&gt;</code>.
      </p>
      <p className="pt-2">
        <Link
          to="/sign-in"
          state={{ from: location.pathname }}
          className={buttonClassName('primary')}
        >
          Sign in
        </Link>
      </p>
    </EmptyState>
  )
}
