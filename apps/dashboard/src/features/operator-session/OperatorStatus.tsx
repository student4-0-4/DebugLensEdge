import { LogIn, LogOut } from 'lucide-react'
import { Link } from 'react-router'

import { Button } from '../../components/ui/Button'
import { buttonClassName } from '../../components/ui/buttonStyles'
import { useOperatorSession } from './operatorSessionContext'

/** The top bar's sign-in state: who is signed in, with sign-out, or a sign-in link. */
export function OperatorStatus() {
  const { session, signOut } = useOperatorSession()

  if (session === null) {
    return (
      <Link to="/sign-in" className={buttonClassName('secondary', 'px-2.5 py-1 text-xs')}>
        <LogIn aria-hidden="true" className="size-3.5" />
        Sign in
      </Link>
    )
  }
  return (
    <div className="flex items-center gap-2">
      <p className="hidden text-xs text-fg-muted sm:block">
        Signed in as <span className="font-medium text-fg">{session.operatorName}</span> (
        {session.role})
      </p>
      <Button onClick={signOut} className="px-2.5 py-1 text-xs whitespace-nowrap">
        <LogOut aria-hidden="true" className="size-3.5" />
        Sign out
      </Button>
    </div>
  )
}
