import type { PageKind } from './api'
import { KIND_ICONS } from './kinds'
import { cn } from '@/lib/cn'

/** The icon a person chose for the page, or the icon of its kind. */
export function PageIcon({
  kind,
  icon,
  className,
}: {
  kind: PageKind
  icon: string | null | undefined
  className?: string
}) {
  if (icon) {
    return (
      <span
        aria-hidden
        className={cn(
          'inline-grid size-4 shrink-0 place-items-center text-sm leading-none',
          className,
        )}
      >
        {icon}
      </span>
    )
  }
  const Icon = KIND_ICONS[kind]
  return <Icon aria-hidden className={cn('shrink-0', className)} />
}
