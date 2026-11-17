import { ArrowDown, ArrowUp, Plus } from 'lucide-react'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Avatar } from './Avatar'
import type { Person } from './Avatar'
import { iconSm } from './icon'

/** Lines only, no outer frame; numbers and dates use tabular figures. */
export function Table({ className, ...props }: ComponentProps<'table'>) {
  return <table className={cn('w-full border-collapse text-sm', className)} {...props} />
}

export function TableHeader(props: ComponentProps<'thead'>) {
  return <thead {...props} />
}

export function TableBody(props: ComponentProps<'tbody'>) {
  return <tbody {...props} />
}

interface TableRowProps extends ComponentProps<'tr'> {
  selected?: boolean
}

export function TableRow({ selected, className, ...props }: TableRowProps) {
  return (
    <tr
      aria-selected={selected}
      className={cn(
        'transition-colors duration-(--duration-fast) ease-out',
        '[tbody_&]:hover:bg-subtle aria-selected:bg-[color-mix(in_srgb,var(--color-secondary-soft)_62%,var(--color-surface))] [tbody_&]:aria-selected:hover:bg-secondary-soft',
        className,
      )}
      {...props}
    />
  )
}

const cellPadding = 'px-3 text-left whitespace-nowrap first:pl-2'

interface TableHeadProps extends ComponentProps<'th'> {
  icon?: ReactNode
  sort?: 'ascending' | 'descending'
  numeric?: boolean
}

export function TableHead({ icon, sort, numeric, className, children, ...props }: TableHeadProps) {
  const SortIcon = sort === 'descending' ? ArrowUp : ArrowDown
  return (
    <th
      scope="col"
      aria-sort={sort}
      className={cn(
        cellPadding,
        'h-8 border-b border-border-strong text-xs font-semibold text-fg-subtle',
        numeric && 'text-right',
        className,
      )}
      {...props}
    >
      <span
        className={cn(
          'inline-flex items-center gap-1.5 [&>svg]:size-3.25 [&>svg]:text-fg-disabled',
          sort && 'text-fg [&>svg:last-child]:text-fg',
        )}
      >
        {icon}
        {children}
        {sort ? <SortIcon aria-hidden /> : null}
      </span>
    </th>
  )
}

interface TableCellProps extends ComponentProps<'td'> {
  /** num: right-aligned figures; date: muted figures; soon: a date that needs attention. */
  variant?: 'default' | 'num' | 'date' | 'soon'
}

const cellVariants = {
  default: '',
  num: 'text-right tabular-nums',
  date: 'tabular-nums text-fg-muted',
  soon: 'tabular-nums font-semibold text-accent-text',
}

export function TableCell({ variant = 'default', className, ...props }: TableCellProps) {
  return (
    <td
      className={cn(cellPadding, 'h-11 border-b border-border', cellVariants[variant], className)}
      {...props}
    />
  )
}

export function CellTitle({ icon, children }: { icon?: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-w-0 items-center gap-2 font-semibold [&>svg]:text-fg-subtle">
      {icon}
      <span className="truncate">{children}</span>
    </div>
  )
}

export function CellPerson({ person }: { person: Person }) {
  return (
    <span className="inline-flex items-center gap-2 text-fg-muted">
      <Avatar {...person} size="sm" decorative />
      {person.name}
    </span>
  )
}

export function CellEmpty({ children }: { children: ReactNode }) {
  return <span className="text-fg-subtle">{children}</span>
}

export function TableAddRow({ className, children, ...props }: ComponentProps<'button'>) {
  return (
    <button
      type="button"
      className={cn(
        'flex h-9 w-full cursor-pointer items-center gap-2 rounded-b-xs px-2 text-sm text-fg-subtle hover:bg-subtle hover:text-fg',
        className,
      )}
      {...props}
    >
      <Plus aria-hidden className={iconSm} />
      {children}
    </button>
  )
}
