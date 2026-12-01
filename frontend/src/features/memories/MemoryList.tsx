import { useVirtualizer } from '@tanstack/react-virtual'
import { useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useProjects } from '@/api/hooks'
import { DotSeparator } from '@/components/ui/Citation'
import { skeletonClasses } from '@/components/ui/Skeleton'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import { usePrefetchItem } from './api'
import type { MemoryItem } from './api'
import { itemLabel, metaParts } from './describe'
import { ItemIcon, ItemLevel, TrustMark, useSourceName, useTypeName } from './marks'

// Two lines (title, then kind, source and project), then checked, level and time.
// On a phone only the level keeps its column and the title may take two lines.
const grid = cn(
  'grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4',
  '@2xl:grid-cols-[minmax(0,1fr)_7.5rem_7rem_6rem]',
)
const showFrom2xl = 'hidden @2xl:block'
const ROW_HEIGHT = 53

export interface MemoryListProps {
  items: MemoryItem[]
  selectedId: string | null
  /** Where a row leads: the side panel on wide screens, the full page on a phone. */
  hrefFor: (item: MemoryItem) => string
  /** The element that scrolls the list. */
  scrollElement: HTMLElement | null
  /** Called when the last rows come into view, to load the next page. */
  onEndReached?: () => void
  checkbox?: (item: MemoryItem, index: number) => ReactNode
  /** How many memories the list holds, said in its header in place of the title column. */
  count?: string
}

/** Moves focus to a rendered row by index. */
export function focusRow(container: HTMLElement | null, index: number) {
  container?.querySelector<HTMLElement>(`[data-row][data-index="${index}"]`)?.focus()
}

/** Puts the keyboard on the first row in view, wherever the list is scrolled. */
export function focusFirstVisible(container: HTMLElement | null) {
  if (!container) return
  // Below the top bar and the sticky column header.
  const top =
    container.getBoundingClientRect().top +
    Number.parseFloat(getComputedStyle(container).paddingTop) +
    32
  const rows = Array.from(container.querySelectorAll<HTMLElement>('[data-row]'))
  rows
    .sort((a, b) => Number(a.dataset.index) - Number(b.dataset.index))
    .find((row) => row.getBoundingClientRect().top >= top - 1)
    ?.focus()
}

export function MemoryList({
  items,
  selectedId,
  hrefFor,
  scrollElement,
  onEndReached,
  count,
  checkbox,
}: MemoryListProps) {
  const { t, i18n } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const projects = useProjects(workspace.id).data ?? []
  const projectName = new Map(projects.map((project) => [project.id, project.name]))
  const sourceName = useSourceName()
  const typeName = useTypeName()
  const prefetch = usePrefetchItem()
  const listRef = useRef<HTMLUListElement>(null)
  const [offset, setOffset] = useState(0)

  const selecting = Boolean(checkbox)

  // The list starts below the page header, inside the same scrolling column.
  useLayoutEffect(() => {
    if (listRef.current && scrollElement) {
      const list = listRef.current.getBoundingClientRect().top
      const scroller = scrollElement.getBoundingClientRect().top
      setOffset(list - scroller + scrollElement.scrollTop)
    }
  }, [scrollElement, selecting])

  // eslint-disable-next-line react-hooks/incompatible-library -- the list re-renders on scroll anyway
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollElement,
    estimateSize: () => ROW_HEIGHT,
    overscan: 12,
    scrollMargin: offset,
    getItemKey: (index) => items[index]?.id ?? index,
  })
  const rows = virtualizer.getVirtualItems()
  const last = rows.at(-1)?.index ?? -1
  const reachedEnd = items.length > 0 && last >= items.length - 8

  useLayoutEffect(() => {
    if (reachedEnd) onEndReached?.()
  }, [reachedEnd, onEndReached])

  function onKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    const down = event.key === 'ArrowDown' || event.key === 'j'
    const up = event.key === 'ArrowUp' || event.key === 'k'
    if (!down && !up) return
    const current = Number((document.activeElement as HTMLElement | null)?.dataset.index ?? -1)
    const next = Math.max(0, Math.min(items.length - 1, current + (down ? 1 : -1)))
    event.preventDefault()
    virtualizer.scrollToIndex(next, { align: 'auto' })
    requestAnimationFrame(() => focusRow(listRef.current, next))
  }

  return (
    <div className="@container">
      <div
        className={cn(
          grid,
          'sticky top-0 z-1 h-8 border-b border-border-strong bg-surface px-4 text-xs font-semibold text-fg-subtle sm:px-8',
        )}
      >
        {count ? (
          <span className="truncate">{count}</span>
        ) : (
          <span aria-hidden className="pl-7">
            {t('list.title')}
          </span>
        )}
        <span aria-hidden className={cn(showFrom2xl, 'text-right')}>
          {t('list.checked')}
        </span>
        <span aria-hidden className={cn(showFrom2xl, isPersonal && 'invisible')}>
          {t('list.level')}
        </span>
        <span aria-hidden className={cn(showFrom2xl, 'text-right')}>
          {t('list.updated')}
        </span>
      </div>
      <ul
        ref={listRef}
        aria-label={t('list.label')}
        onKeyDown={onKeyDown}
        className="relative"
        style={{ height: virtualizer.getTotalSize() }}
      >
        {rows.map((row) => {
          const item = items[row.index]!
          const selected = item.id === selectedId
          const when = item.source_updated_at ?? item.updated_at
          return (
            <li
              key={row.key}
              ref={virtualizer.measureElement}
              data-index={row.index}
              aria-posinset={row.index + 1}
              aria-setsize={-1}
              className="absolute inset-x-0 top-0 border-b border-border"
              style={{ transform: `translateY(${row.start - virtualizer.options.scrollMargin}px)` }}
            >
              {checkbox && (
                <div className="absolute inset-y-0 left-4 z-1 flex items-center sm:left-8">
                  {checkbox(item, row.index)}
                </div>
              )}
              <Link
                to={hrefFor(item)}
                data-row
                data-index={row.index}
                aria-current={selected ? 'true' : undefined}
                onMouseEnter={() => prefetch(item.id)}
                onFocus={() => prefetch(item.id)}
                className={cn(
                  grid,
                  'group min-h-13 px-4 py-2.5 text-sm outline-none sm:px-8',
                  'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
                  'focus-visible:bg-subtle focus-visible:shadow-[inset_2px_0_0_var(--color-focus)]',
                  checkbox && 'pl-12 sm:pl-16',
                  selected &&
                    'bg-[color-mix(in_srgb,var(--color-secondary-soft)_62%,var(--color-surface))] hover:bg-secondary-soft focus-visible:bg-secondary-soft',
                )}
              >
                <span className="flex min-w-0 items-center gap-3">
                  <ItemIcon item={item} className="shrink-0" />
                  <span className="grid min-w-0 leading-snug">
                    <span
                      className={cn(
                        'truncate text-md font-semibold text-fg @max-2xl:line-clamp-2 @max-2xl:whitespace-normal',
                        !item.title && 'font-medium text-fg-muted',
                      )}
                    >
                      {itemLabel(item) || t('list.untitled')}
                    </span>
                    <span className="flex min-w-0 items-center gap-1.5 text-xs text-fg-subtle">
                      {metaParts([
                        typeName(item),
                        sourceName(item.source_type),
                        projectName.get(item.project_id),
                      ]).map((part, index) => (
                        <span
                          key={index}
                          className="flex min-w-0 items-center gap-1.5 truncate last:shrink"
                        >
                          {index ? <DotSeparator /> : null}
                          <span className="truncate">{part}</span>
                        </span>
                      ))}
                    </span>
                  </span>
                </span>
                <span className={cn(showFrom2xl, 'justify-self-end')}>
                  <TrustMark item={item} />
                </span>
                <span className={cn(isPersonal && 'invisible')}>
                  <ItemLevel rank={item.level_rank} plain />
                </span>
                <time
                  dateTime={when}
                  title={formatDateTime(when, i18n.language)}
                  className={cn(
                    showFrom2xl,
                    'text-right text-sm whitespace-nowrap text-fg-muted tabular-nums',
                  )}
                >
                  {formatRelative(when, i18n.language)}
                </time>
              </Link>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

/** Rows shaped like the list while it loads, so nothing jumps when it arrives. */
export function MemoryListSkeleton({ rows = 8 }: { rows?: number }) {
  const { t } = useTranslation()
  return (
    <div aria-busy className="@container">
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="h-8 border-b border-border-strong" />
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className={cn(grid, 'h-13 border-b border-border px-4 sm:px-8')}
          style={{ opacity: 1 - index * 0.09 }}
        >
          <span className="flex items-center gap-3">
            <span className={cn(skeletonClasses, 'size-4 shrink-0')} />
            <span className="grid flex-1 gap-1.5">
              <span
                className={cn(skeletonClasses, 'h-3')}
                style={{ width: `${[62, 48, 71, 39, 55, 66, 44, 58][index % 8]}%` }}
              />
              <span className={cn(skeletonClasses, 'h-2 w-1/4')} />
            </span>
          </span>
          <span className={cn(showFrom2xl, skeletonClasses, 'ml-auto h-3 w-16')} />
          <span className={cn(skeletonClasses, 'h-3 w-16')} />
          <span className={cn(showFrom2xl, skeletonClasses, 'ml-auto h-3 w-12')} />
        </div>
      ))}
    </div>
  )
}
