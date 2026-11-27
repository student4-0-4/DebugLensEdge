/** How long a downloaded file's object URL stays valid; some browsers read it after the click. */
const REVOKE_AFTER_MS = 60_000

/**
 * Hand a file to the browser to save under `fileName`, as a download link would.
 *
 * The file never leaves the browser: it is offered from an object URL that is
 * revoked a minute later.
 */
export function saveFile(file: Blob, fileName: string): void {
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  link.hidden = true
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => {
    URL.revokeObjectURL(url)
  }, REVOKE_AFTER_MS)
}

/** A file size for people: `512 bytes`, `12.3 KB`, `4.5 MB`. */
export function formatBytes(bytes: number): string {
  if (bytes < 1000) {
    return `${String(bytes)} ${bytes === 1 ? 'byte' : 'bytes'}`
  }
  if (bytes < 1_000_000) {
    return `${(bytes / 1000).toFixed(1)} KB`
  }
  return `${(bytes / 1_000_000).toFixed(1)} MB`
}
