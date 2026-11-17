import { useVirtualizer } from '@tanstack/react-virtual'
import { useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useProjects } from '@/api/hooks'
import { iconSm } from '@/components/ui/icon'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import { usePrefetchItem } from './api'
import type { MemoryItem } from './api'
import { itemLabel, sourceVars } from './describe'
import { ItemIcon, ItemLevel, TrustMark, useSourceName, useTypeName } from './marks'

// Title, kind, source, project, level, time. Columns drop out as the list narrows.
const grid = cn(
  'grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4',
  '@3xl:grid-cols-[minmax(0,1fr)_7rem_7.5rem_7rem_5.5rem]',
  '@5xl:grid-cols-[minmax(0,1fr)_7rem_7.5rem_8rem_7rem_5.5rem]',
)
const showFrom2xl = 'hidden @3xl:block'
const showFrom4xl = 'hidden @5xl:block'
const ROW_HEIGHT = 41

interface MemoryListProps {
  items: MemoryItem[]
  selectedId: string | null
  /** Where a row leads: the side panel on wide screens, the full page on a phone. */
  hrefFor: (item: MemoryItem) => string
  /** The element that scrolls the list. */
  scrollElement: HTMLElement | null
  /** Called when the last rows come into view, to load the next page. */
  onEndReached?: () => void
}

/** Moves focus to a rendered row by index. */
export function focusRow(container: HTMLElement | null, index: number) {
  container?.querySelector<HTMLElement>(`[data-row][data-index="${index}"]`)?.focus()
}

/** Puts the keyboard on the first row in view, wherever the list is scrolled. */
export function focusFirstVisible(container: HTMLElement | null) {
  if (!container) return
  // Below the sticky column header.
  const top = container.getBoundingClientRect().top + 32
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

  // The list starts below the page header, inside the same scrolling column.
  useLayoutEffect(() => {
    if (listRef.current && scrollElement) {
      const list = listRef.current.getBoundingClientRect().top
      const scroller = scrollElement.getBoundingClientRect().top
      setOffset(list - scroller + scrollElement.scrollTop)
    }
  }, [scrollElement])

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
        aria-hidden
        className={cn(
          grid,
          'sticky top-0 z-1 h-8 border-b border-border bg-surface px-5 text-xs font-semibold text-fg-subtle sm:px-8',
        )}
      >
        <span className="pl-6">{t('list.title')}</span>
        <span className={showFrom2xl}>{t('list.kind')}</span>
        <span className={showFrom2xl}>{t('list.source')}</span>
        <span className={showFrom4xl}>{t('list.project')}</span>
        <span className={cn(showFrom2xl, isPersonal && 'invisible')}>{t('list.level')}</span>
        <span className="text-right">{t('list.updated')}</span>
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
              <Link
                to={hrefFor(item)}
                data-row
                data-index={row.index}
                aria-current={selected ? 'true' : undefined}
                onMouseEnter={() => prefetch(item.id)}
                onFocus={() => prefetch(item.id)}
                className={cn(
                  grid,
                  'group min-h-10 px-5 py-1.5 text-sm outline-none sm:px-8',
                  'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
                  'focus-visible:bg-subtle focus-visible:shadow-[inset_2px_0_0_var(--color-focus)]',
                  selected &&
                    'bg-secondary-soft shadow-[inset_2px_0_0_var(--color-secondary)] hover:bg-secondary-soft focus-visible:bg-secondary-soft',
                )}
              >
                <span className="flex min-w-0 items-center gap-2.5">
                  <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
                  <span className="min-w-0">
                    <span
                      className={cn(
                        'block truncate font-medium text-fg',
                        !item.title && 'font-normal text-fg-muted',
                      )}
                    >
                      {itemLabel(item) || t('list.untitled')}
                    </span>
                    {/* On a phone the columns fold into one quiet line. */}
                    <span className="block truncate text-xs text-fg-subtle @3xl:hidden">
                      {[
                        typeName(item),
                        sourceName(item.source_type),
                        projectName.get(item.project_id),
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                  <span className="ml-auto flex shrink-0 items-center pl-1">
                    <TrustMark item={item} compact />
                  </span>
                </span>
                <span className={cn(showFrom2xl, 'truncate text-fg-muted')}>{typeName(item)}</span>
                <span
                  className={cn(
                    showFrom2xl,
                    sourceVars(item.source_type),
                    'truncate text-fg-muted',
                  )}
                >
                  <i
                    aria-hidden
                    className="mr-1.5 inline-block size-1.5 rounded-full bg-(--source) align-middle"
                  />
                  {sourceName(item.source_type)}
                </span>
                <span className={cn(showFrom4xl, 'truncate text-fg-muted')}>
                  {projectName.get(item.project_id) ?? ''}
                </span>
                <span className={cn(showFrom2xl, isPersonal && 'invisible')}>
                  <ItemLevel rank={item.level_rank} plain />
                </span>
                <span className="flex flex-col items-end gap-1">
                  <time
                    dateTime={when}
                    title={formatDateTime(when, i18n.language)}
                    className="text-xs whitespace-nowrap text-fg-subtle tabular-nums"
                  >
                    {formatRelative(when, i18n.language)}
                  </time>
                  {isPersonal ? null : (
                    <span className="@3xl:hidden">
                      <ItemLevel rank={item.level_rank} plain />
                    </span>
                  )}
                </span>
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
      <div className="h-8 border-b border-border" />
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className={cn(grid, 'h-10 border-b border-border px-5 sm:px-8')}
          style={{ opacity: 1 - index * 0.09 }}
        >
          <span className="flex items-center gap-2.5">
            <span className="size-3.5 shrink-0 rounded-xs bg-muted" />
            <span
              className="h-3 rounded-xs bg-muted"
              style={{ width: `${[62, 48, 71, 39, 55, 66, 44, 58][index % 8]}%` }}
            />
          </span>
          <span className={cn(showFrom2xl, 'h-3 w-14 rounded-xs bg-muted')} />
          <span className={cn(showFrom2xl, 'h-3 w-16 rounded-xs bg-muted')} />
          <span className={cn(showFrom4xl, 'h-3 w-16 rounded-xs bg-muted')} />
          <span className={cn(showFrom2xl, 'h-5 w-18 rounded-xs bg-muted')} />
          <span className="ml-auto h-3 w-12 rounded-xs bg-muted" />
        </div>
      ))}
    </div>
  )
}
