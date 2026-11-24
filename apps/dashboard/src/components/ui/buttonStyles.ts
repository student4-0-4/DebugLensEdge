import { cx } from '../../lib/cx'

export type ButtonVariant = 'primary' | 'secondary'

const variantClasses: Record<ButtonVariant, string> = {
  primary: 'border-transparent bg-accent-strong text-white hover:bg-accent-strong/85',
  secondary: 'border-line-strong bg-surface-raised text-fg hover:border-accent/50 hover:text-white',
}

/** Class names for button-styled elements (also used for links that look like buttons). */
export function buttonClassName(variant: ButtonVariant, className?: string): string {
  return cx(
    'inline-flex items-center justify-center gap-2 rounded-lg border px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-60',
    variantClasses[variant],
    className,
  )
}
