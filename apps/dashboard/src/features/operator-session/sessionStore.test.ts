import { describe, expect, it, vi } from 'vitest'

import { TEST_SESSION } from '../../test/renderApp'
import { isOperatorToken, OperatorSessionStore, SESSION_STORAGE_KEY } from './sessionStore'

function failingStorage(): Storage {
  const fail = () => {
    throw new DOMException('Storage is disabled.', 'SecurityError')
  }
  return {
    length: 0,
    clear: fail,
    getItem: fail,
    key: fail,
    removeItem: fail,
    setItem: fail,
  }
}

describe('OperatorSessionStore', () => {
  it('starts signed out', () => {
    const store = new OperatorSessionStore(window.sessionStorage)

    expect(store.getSnapshot()).toEqual({ session: null, expired: false })
  })

  it('keeps the session in session storage for this tab', () => {
    const store = new OperatorSessionStore(window.sessionStorage)
    store.signIn(TEST_SESSION)

    expect(new OperatorSessionStore(window.sessionStorage).getSnapshot().session).toEqual(
      TEST_SESSION,
    )
    expect(window.localStorage.length).toBe(0)
    expect(document.cookie).toBe('')
  })

  it('forgets the session when signing out', () => {
    const store = new OperatorSessionStore(window.sessionStorage)
    store.signIn(TEST_SESSION)

    store.signOut()

    expect(store.getSnapshot()).toEqual({ session: null, expired: false })
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })

  it('marks a session the API stopped accepting as expired', () => {
    const store = new OperatorSessionStore(window.sessionStorage)
    store.signIn(TEST_SESSION)

    store.expire()

    expect(store.getSnapshot()).toEqual({ session: null, expired: true })
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })

  it('ignores expiry while signed out', () => {
    const store = new OperatorSessionStore(window.sessionStorage)

    store.expire()

    expect(store.getSnapshot().expired).toBe(false)
  })

  it.each(['not json', '{}', '{"token": "dlt_x", "operatorName": "alice"}', '[]'])(
    'discards an unusable stored value: %s',
    (stored) => {
      window.sessionStorage.setItem(SESSION_STORAGE_KEY, stored)

      const store = new OperatorSessionStore(window.sessionStorage)

      expect(store.getSnapshot().session).toBeNull()
      if (stored !== 'not json') {
        expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
      }
    },
  )

  it('keeps working in memory when storage is refused', () => {
    const store = new OperatorSessionStore(failingStorage())

    store.signIn(TEST_SESSION)

    expect(store.getSnapshot().session).toEqual(TEST_SESSION)
    store.signOut()
    expect(store.getSnapshot().session).toBeNull()
  })

  it('notifies subscribers of every change until they unsubscribe', () => {
    const store = new OperatorSessionStore(null)
    const listener = vi.fn()
    const unsubscribe = store.subscribe(listener)

    store.signIn(TEST_SESSION)
    store.signOut()
    unsubscribe()
    store.signIn(TEST_SESSION)

    expect(listener).toHaveBeenCalledTimes(2)
  })
})

describe('isOperatorToken', () => {
  it.each([
    [`dlo_${'a'.repeat(43)}`, true],
    [`dlo_${'A-_9'.repeat(10)}abc`, true],
    [`dlt_${'a'.repeat(43)}`, false],
    [`dlo_${'a'.repeat(42)}`, false],
    [` dlo_${'a'.repeat(43)}`, false],
    ['', false],
  ])('%s → %s', (value, expected) => {
    expect(isOperatorToken(value)).toBe(expected)
  })
})
