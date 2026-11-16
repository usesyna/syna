import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { iconLg } from './icon'

interface EmptyStateProps {
  /** A lucide icon component, drawn at the large size. */
  icon?: LucideIcon
  title: ReactNode
  /** What will appear here and how to get it there. */
  description: ReactNode
  /** The first step, usually a primary and a secondary button. */
  actions?: ReactNode
  titleAs?: 'h2' | 'h3'
  className?: string
}

/** No dead ends: says what the area is for and offers the next action. */
export function EmptyState({
  icon: Icon,
  title,
  description,
  actions,
  titleAs: Title = 'h3',
  className,
}: EmptyStateProps) {
  return (
    <div className={cn('grid max-w-95 justify-items-start gap-1', className)}>
      {Icon ? <Icon aria-hidden className={cn(iconLg, 'mb-2 text-fg-subtle')} /> : null}
      <Title className="font-display text-xl leading-snug font-semibold tracking-heading">
        {title}
      </Title>
      <p className="text-fg-muted">{description}</p>
      {actions ? <div className="mt-3 flex flex-wrap gap-2">{actions}</div> : null}
    </div>
  )
}
