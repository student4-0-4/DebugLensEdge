const timeFormatter = new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' })
const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'medium',
})

/**
 * Format an RFC 3339 timestamp from the API as local date and time. Values
 * that are not dates are shown as they are.
 */
export function formatDateTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : dateTimeFormatter.format(date)
}

/** Format a timestamp as a local wall-clock time, for example "14:03:27". */
export function formatTime(date: Date): string {
  return timeFormatter.format(date)
}

/** Format a duration given in milliseconds, for example "12 ms". */
export function formatMilliseconds(milliseconds: number): string {
  return `${Math.round(milliseconds)} ms`
}

/** Format a whole number of seconds from milliseconds, for example "10 s". */
export function formatSeconds(milliseconds: number): string {
  return `${Math.round(milliseconds / 1000)} s`
}
