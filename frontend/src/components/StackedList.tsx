import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** A table read on a phone: one block per row, divided by hairlines like the table rows. */
export function StackedList({ className, ...props }: ComponentProps<'ul'>) {
  return <ul className={cn('border-y border-border', className)} {...props} />
}

interface StackedItemProps extends Omit<ComponentProps<'li'>, 'title'> {
  /** The first line, usually the name. */
  title: ReactNode
  /** Buttons on the right of the title. */
  actions?: ReactNode
}

export function StackedItem({ title, actions, className, children, ...props }: StackedItemProps) {
  return (
    <li
      className={cn('grid gap-1.5 border-b border-border py-3 text-sm last:border-b-0', className)}
      {...props}
    >
      <div className="flex min-w-0 items-start gap-2">
        <div className="min-w-0 flex-1">{title}</div>
        {actions ? <div className="-my-1 flex shrink-0 gap-1">{actions}</div> : null}
      </div>
      {children}
    </li>
  )
}

/** One "label: value" line inside a stacked item. */
export function StackedField({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-fg-muted">
      <span className="text-xs font-semibold text-fg-subtle">{label}</span>
      {children}
    </div>
  )
}
