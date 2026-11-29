/**
 * The data of the workflow tests: gateway-01 sends the simulator's incident
 * story (a stalled fan, overheating, and a burst of errors in one trace), and
 * the API's example rules turn it into one incident.
 */
import { expect, test as setup } from '@playwright/test'

import { addDevice, addOperator, getJson, tellIncidentStory, uniqueName } from './stack'

interface IncidentList {
  readonly incidents: readonly {
    readonly finding_count: number
    readonly hypothesis_count: number
  }[]
}

setup('gateway-01 tells the incident story', async () => {
  setup.setTimeout(180_000)
  const deviceToken = addDevice('gateway-01')
  const operatorToken = addOperator(uniqueName('seed-viewer'), 'viewer')

  tellIncidentStory(deviceToken)

  await expect
    .poll(
      async () => {
        const body = (await getJson('/api/v1/incidents', operatorToken)) as IncidentList
        return body.incidents.map((incident) => [incident.finding_count, incident.hypothesis_count])
      },
      { message: 'one incident with three findings and three hypotheses', timeout: 60_000 },
    )
    .toEqual([[3, 3]])
})
