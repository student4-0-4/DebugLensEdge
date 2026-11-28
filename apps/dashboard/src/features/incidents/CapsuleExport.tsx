import { Download } from 'lucide-react'
import { useState } from 'react'

import { Button } from '../../components/ui/Button'
import { Panel } from '../../components/ui/Panel'
import { formatBytes, saveFile } from '../../lib/download'
import { mayDo, useOperatorSession } from '../operator-session/operatorSessionContext'
import { capsuleFileName, getBlob, incidentCapsulePath } from '../operator-session/queryClient'

type ExportState =
  | { readonly status: 'idle' }
  | { readonly status: 'exporting' }
  | { readonly status: 'saved'; readonly bytes: number }
  | { readonly status: 'failed'; readonly reason: string }

const DESCRIPTION =
  'A ZIP file of this incident for sharing and offline review: its findings, hypotheses, and events as stored, the rule definitions, a report that opens in any browser, and SHA-256 checksums.'

/** Exports an incident as an Incident Capsule, a ZIP file the browser saves (ADR-014). */
export function CapsuleExport({ incidentId }: { readonly incidentId: string }) {
  const { session, fetchFn, expire, refresh } = useOperatorSession()
  const [state, setState] = useState<ExportState>({ status: 'idle' })
  const fileName = capsuleFileName(incidentId)

  if (session !== null && !mayDo(session, 'export_capsules')) {
    return (
      <Panel title="Incident Capsule" description={DESCRIPTION}>
        <p className="text-sm text-fg-muted">
          Your role, {session.role}, does not permit exporting capsules: a capsule takes the
          incident&apos;s event content out of this installation. Operators with the responder or
          admin role can export it. An administrator changes roles on the API host with{' '}
          <code className="font-mono">debuglens-api operators set-role</code>.
        </p>
      </Panel>
    )
  }

  const exportCapsule = async () => {
    if (session === null) {
      return
    }
    setState({ status: 'exporting' })
    const result = await getBlob(incidentCapsulePath(incidentId), {
      token: session.token,
      fetchFn,
    })
    if (result.kind === 'ok') {
      saveFile(result.data, fileName)
      setState({ status: 'saved', bytes: result.data.size })
    } else if (result.kind === 'unauthorized') {
      expire()
    } else if (result.kind === 'failed') {
      setState({ status: 'failed', reason: result.reason })
      if (result.forbidden === true) {
        void refresh() // the role changed since sign-in
      }
    } else {
      setState({ status: 'idle' })
    }
  }

  return (
    <Panel
      title="Incident Capsule"
      description={DESCRIPTION}
      actions={
        <Button
          onClick={() => {
            void exportCapsule()
          }}
          disabled={state.status === 'exporting'}
        >
          <Download aria-hidden="true" className="size-4" />
          {state.status === 'exporting' ? 'Exporting…' : 'Export capsule'}
        </Button>
      }
    >
      <p className="text-sm text-warning">
        The capsule contains this incident&apos;s event content as stored. Share it only with people
        who may see that content. The export is recorded in the audit log with your operator name.
      </p>
      {state.status === 'saved' ? (
        <p role="status" className="mt-2 text-sm text-fg-muted">
          The capsule <span className="font-mono">{fileName}</span> ({formatBytes(state.bytes)}) was
          handed to your browser to save.
        </p>
      ) : null}
      {state.status === 'failed' ? (
        <p role="alert" className="mt-2 text-sm text-critical">
          The capsule could not be exported. {state.reason}
        </p>
      ) : null}
    </Panel>
  )
}
