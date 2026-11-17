import { ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

const chevronClasses = (collapsed: boolean) =>
  cn(
    'size-3 shrink-0 transition-[transform,opacity] duration-(--duration-fast) ease-out',
    collapsed
      ? 'opacity-100'
      : 'rotate-90 opacity-0 group-hover/row:opacity-100 group-focus-within/row:opacity-100',
  )

const buttonClasses =
  'inline-flex min-w-0 cursor-pointer items-center gap-1 rounded-xs hover:text-fg focus-visible:shadow-focus focus-visible:outline-none'

/**
 * The title of a sidebar section as the switch that folds it: a chevron shows on hover, and
 * stays while the section is folded.
 */
export function SectionToggle({
  collapsed,
  onToggle,
  controls,
  children,
}: {
  collapsed: boolean
  onToggle: () => void
  controls: string
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-expanded={!collapsed}
      aria-controls={controls}
      onClick={onToggle}
      draggable={false}
      className={buttonClasses}
    >
      <span className="min-w-0 truncate">{children}</span>
      <ChevronRight aria-hidden className={chevronClasses(collapsed)} />
    </button>
  )
}

/** The chevron alone, for a section whose title is a link of its own. */
export function SectionChevron({
  collapsed,
  onToggle,
  controls,
  name,
}: {
  collapsed: boolean
  onToggle: () => void
  controls: string
  name: string
}) {
  const { t } = useTranslation('sidebar')
  return (
    <button
      type="button"
      aria-expanded={!collapsed}
      aria-controls={controls}
      aria-label={t(collapsed ? 'sections.expand' : 'sections.collapse', { name })}
      onClick={onToggle}
      draggable={false}
      className={cn(buttonClasses, 'p-0.5')}
    >
      <ChevronRight aria-hidden className={chevronClasses(collapsed)} />
    </button>
  )
}
