import { Radar } from 'lucide-react'
import { Link, useLocation } from 'react-router'

import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'

export function NotFoundPage() {
  const { pathname } = useLocation()
  return (
    <>
      <PageHeader title="Page not found" description="There is no page at this address." />
      <EmptyState icon={Radar} title={`Nothing at ${pathname}`}>
        <p>The address may be mistyped, or it may belong to a feature that does not exist yet.</p>
        <p>
          <Link to="/" className="font-medium text-accent hover:underline">
            Go to the overview
          </Link>
        </p>
      </EmptyState>
    </>
  )
}
