import { useId, useState, type SubmitEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'

import { Button } from '../components/ui/Button'
import { buttonClassName } from '../components/ui/buttonStyles'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { useOperatorSession } from '../features/operator-session/operatorSessionContext'
import { getJson, OPERATOR_PATH, parseOperator } from '../features/operator-session/queryClient'
import { isOperatorToken } from '../features/operator-session/sessionStore'

const DEFAULT_TARGET = '/events'

/** Where to go after signing in: the page that asked for it, if it is one of ours. */
function returnPath(state: unknown): string {
  if (typeof state === 'object' && state !== null && 'from' in state) {
    const from = (state as { readonly from: unknown }).from
    if (typeof from === 'string' && from.startsWith('/') && !from.startsWith('//')) {
      return from === '/sign-in' ? DEFAULT_TARGET : from
    }
  }
  return DEFAULT_TARGET
}

export function SignInPage() {
  const { session, expired, signIn, signOut, fetchFn } = useOperatorSession()
  const navigate = useNavigate()
  const location = useLocation()
  const inputId = useId()
  const hintId = useId()
  const [token, setToken] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault()
    const candidate = token.trim()
    if (!isOperatorToken(candidate)) {
      setError(
        'This is not an operator token. Operator tokens start with dlo_ and are printed by ' +
          'debuglens-api operators add <name>.',
      )
      return
    }
    setBusy(true)
    setError(null)
    const result = await getJson(OPERATOR_PATH, parseOperator, { token: candidate, fetchFn })
    setBusy(false)
    switch (result.kind) {
      case 'ok':
        setToken('')
        signIn({
          token: candidate,
          operatorName: result.data.name,
          role: result.data.role,
          permissions: result.data.permissions,
        })
        void navigate(returnPath(location.state))
        return
      case 'unauthorized':
        setError('The API did not accept this token. It may have been rotated or revoked.')
        return
      case 'failed':
        setError(result.reason)
        return
      case 'aborted':
        return
    }
  }

  return (
    <>
      <PageHeader
        title="Sign in"
        description="Operators sign in with an operator token to see stored devices and events. Their role says what else they may do."
      />
      <div className="max-w-xl">
        {session === null ? (
          <Panel
            title="Operator sign-in"
            description="Tokens are issued on the API host with debuglens-api operators add <name>."
          >
            {expired ? (
              <p role="alert" className="mb-4 text-sm text-warning">
                You were signed out: the API no longer accepts your previous token.
              </p>
            ) : null}
            <form
              noValidate
              onSubmit={(event) => {
                void submit(event)
              }}
              className="space-y-4"
            >
              <div>
                <label htmlFor={inputId} className="block text-sm font-medium text-fg">
                  Operator token
                </label>
                <input
                  id={inputId}
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={token}
                  onChange={(event) => {
                    setToken(event.target.value)
                  }}
                  aria-describedby={hintId}
                  aria-invalid={error !== null}
                  className="mt-1.5 block w-full rounded-lg border border-line-strong bg-surface-sunken px-3 py-2 font-mono text-sm text-fg placeholder:text-fg-subtle"
                  placeholder="dlo_…"
                />
                <p id={hintId} className="mt-1.5 text-xs text-fg-subtle">
                  The token is kept in this browser tab only and is forgotten when the tab closes.
                </p>
              </div>
              {error === null ? null : (
                <p role="alert" className="text-sm text-critical">
                  {error}
                </p>
              )}
              <Button type="submit" variant="primary" disabled={busy}>
                {busy ? 'Checking…' : 'Sign in'}
              </Button>
            </form>
          </Panel>
        ) : (
          <Panel
            title="Signed in"
            description={`You are signed in as ${session.operatorName}, with the role ${session.role}.`}
          >
            <div className="flex flex-wrap gap-3">
              <Link to="/events" className={buttonClassName('primary')}>
                Go to events
              </Link>
              <Button onClick={signOut}>Sign out</Button>
            </div>
          </Panel>
        )}
      </div>
    </>
  )
}
