const timeFormatter = new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' })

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
