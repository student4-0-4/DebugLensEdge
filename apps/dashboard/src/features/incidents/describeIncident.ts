import type { IncidentRecord } from '../operator-session/types'
import { joinWords } from './describeHypothesis'

/** The name of an incident: its findings' titles, earliest first, and how many more there are. */
export function incidentHeadline(incident: IncidentRecord): string {
  const shown = joinWords(incident.titles)
  const others = incident.findingCount - incident.titles.length
  if (others <= 0 || incident.titles.length === 0) {
    return shown || 'Incident'
  }
  // Titles are distinct, so further findings may repeat a title already named.
  return `${shown}, ${String(incident.findingCount)} findings in all`
}

/** The devices of an incident: `gateway-01`, `a, b, and 3 more`. */
export function deviceList(incident: IncidentRecord): string {
  const unlisted = incident.deviceCount - incident.deviceIds.length
  const listed = incident.deviceIds.join(', ')
  return unlisted > 0 ? `${listed}, and ${String(unlisted)} more` : listed
}

/** The devices of an incident with a label: `Device gateway-01`, `Devices a, b`. */
export function incidentDevices(incident: IncidentRecord): string {
  return `${incident.deviceCount === 1 ? 'Device' : 'Devices'} ${deviceList(incident)}`
}

/** `one finding`, `3 findings`: a count with its noun. */
export function countOf(count: number, singular: string, plural = `${singular}s`): string {
  return count === 1 ? `one ${singular}` : `${String(count)} ${plural}`
}
