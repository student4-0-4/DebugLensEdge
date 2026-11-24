import { useDocumentTitle } from '../../lib/useDocumentTitle'

interface PageHeaderProps {
  readonly title: string
  readonly description: string
}

/** Page heading (the page's only `h1`); also sets the document title. */
export function PageHeader({ title, description }: PageHeaderProps) {
  useDocumentTitle(title)
  return (
    <div className="mb-8 border-b border-line pb-6">
      <h1 className="text-2xl font-semibold tracking-tight text-fg">{title}</h1>
      <p className="mt-2 max-w-3xl text-sm leading-6 text-fg-muted">{description}</p>
    </div>
  )
}
