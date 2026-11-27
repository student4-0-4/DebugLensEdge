import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { formatBytes, saveFile } from './download'

describe('saveFile', () => {
  const clicked: {
    readonly href: string
    readonly download: string
    readonly attached: boolean
  }[] = []

  const createObjectUrl = vi.fn<(file: Blob) => string>(() => 'blob:capsule')
  const revokeObjectUrl = vi.fn<(url: string) => void>()

  beforeEach(() => {
    clicked.length = 0
    vi.useFakeTimers()
    createObjectUrl.mockClear()
    revokeObjectUrl.mockClear()
    URL.createObjectURL = createObjectUrl
    URL.revokeObjectURL = revokeObjectUrl
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push({ href: this.href, download: this.download, attached: this.isConnected })
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('offers the file under its name and revokes its URL later', () => {
    const file = new Blob(['zip'], { type: 'application/zip' })

    saveFile(file, 'debuglens-capsule-x.zip')

    expect(createObjectUrl).toHaveBeenCalledWith(file)
    expect(clicked).toEqual([
      { href: 'blob:capsule', download: 'debuglens-capsule-x.zip', attached: true },
    ])
    expect(document.querySelector('a[download]')).toBeNull()
    expect(revokeObjectUrl).not.toHaveBeenCalled()

    vi.advanceTimersByTime(60_000)

    expect(revokeObjectUrl).toHaveBeenCalledWith('blob:capsule')
  })
})

describe('formatBytes', () => {
  it.each([
    [1, '1 byte'],
    [512, '512 bytes'],
    [12_345, '12.3 KB'],
    [4_500_000, '4.5 MB'],
  ])('%d bytes is %s', (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected)
  })
})
