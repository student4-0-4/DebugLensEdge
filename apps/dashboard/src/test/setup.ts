import '@testing-library/jest-dom/vitest'

import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// jsdom does not implement matchMedia. The layout only listens for changes,
// so a static "no match" query backed by a real EventTarget is enough.
Object.defineProperty(window, 'matchMedia', {
  configurable: true,
  writable: true,
  value: (query: string) =>
    Object.assign(new EventTarget(), {
      matches: false,
      media: query,
      onchange: null,
    }) as MediaQueryList,
})

afterEach(() => {
  cleanup()
  window.sessionStorage.clear() // no operator session leaks into the next test
})
