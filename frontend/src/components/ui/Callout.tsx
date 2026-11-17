import { TriangleAlert, FileText, Flag } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

type CalloutTone = 'note' | 'decision' | 'warning'

const toneClasses: Record<CalloutTone, { box: string; accent: string; icon: ReactNode }> = {
  note: {
    box: 'border-border bg-subtle',
    accent: '',
    icon: <FileText aria-hidden />,
  },
  decision: {
    box: 'border-[color-mix(in_srgb,var(--color-secondary-text)_14%,transparent)] bg-secondary-soft',
    accent: 'text-secondary-text',
    icon: <Flag aria-hidden />,
  },
  warning: {
    box: 'border-[color-mix(in_srgb,var(--color-warning-text)_14%,transparent)] bg-warning-soft',
    accent: 'text-warning-text',
    icon: <TriangleAlert aria-hidden />,
  },
}

interface CalloutProps {
  tone?: CalloutTone
  /** A one-word lead such as "Decision" or "Risk". */
  label?: ReactNode
  icon?: ReactNode
  children: ReactNode
  className?: string
}

/** One thing in a page that must not be skimmed past. */
export function Callout({ tone = 'note', label, icon, children, className }: CalloutProps) {
  const style = toneClasses[tone]
  return (
    <div
      className={cn(
        'flex items-start gap-3 rounded-md border px-4 py-3 leading-normal',
        style.box,
        className,
      )}
    >
      <span className={cn('mt-[0.25em] flex text-fg-subtle', style.accent)}>
        {icon ?? style.icon}
      </span>
      <p>
        {label ? <span className={cn('mr-[0.25em] font-bold', style.accent)}>{label}</span> : null}{' '}
        {children}
      </p>
    </div>
  )
}
