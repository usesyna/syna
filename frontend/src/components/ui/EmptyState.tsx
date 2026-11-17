import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

interface EmptyStateProps {
  /** Accepted for older callers and not drawn: empty states are typographic. */
  icon?: LucideIcon
  title: ReactNode
  /** What will appear here and how to get it there. */
  description: ReactNode
  /** The first step, usually a primary and a secondary button. */
  actions?: ReactNode
  titleAs?: 'h2' | 'h3'
  className?: string
}

/**
 * No dead ends: says what the area is for and offers the next action. Left
 * aligned and typographic: a title, one sentence, the actions. No icon tile.
 */
export function EmptyState({
  title,
  description,
  actions,
  titleAs: Title = 'h3',
  className,
}: EmptyStateProps) {
  return (
    <div className={cn('grid max-w-110 justify-items-start gap-2', className)}>
      <Title className="font-display text-xl leading-tight font-semibold tracking-heading text-balance">
        {title}
      </Title>
      <p className="max-w-[48ch] text-sm leading-normal text-fg-muted">{description}</p>
      {actions ? <div className="mt-2 flex flex-wrap gap-2">{actions}</div> : null}
    </div>
  )
}
