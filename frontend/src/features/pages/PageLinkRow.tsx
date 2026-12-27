import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { cn } from '@/lib/cn'
import { timeAgo } from './time'

/**
 * One line of a list of pages under a page: icon, title, the place it lives in and when it
 * changed. The lines of "Linked from" and of "Sub-pages" look the same.
 */
export function PageLinkRow({
  to,
  icon,
  title,
  untitled,
  place,
  updatedAt,
}: {
  to: string
  icon: ReactNode
  title: string
  /** The title is a placeholder, shown quieter. */
  untitled?: boolean
  place?: string
  updatedAt: string
}) {
  const { i18n } = useTranslation('pages')
  return (
    <Link
      to={to}
      className={cn(
        'flex h-8 pointer-coarse:h-11 items-center gap-2 rounded-sm px-2 text-sm',
        'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:bg-subtle',
      )}
    >
      {icon}
      <span className={cn('min-w-0 truncate font-medium', untitled && 'text-fg-muted')}>
        {title}
      </span>
      {place ? <span className="min-w-0 truncate text-xs text-fg-subtle">{place}</span> : null}
      <span className="ml-auto shrink-0 text-xs text-fg-subtle tabular-nums">
        {timeAgo(updatedAt, i18n.language)}
      </span>
    </Link>
  )
}
