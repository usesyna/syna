import { useVirtualizer } from '@tanstack/react-virtual'
import { ArrowDown } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Project } from '@/api/hooks'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import type { FileSort, ProjectFile, SortOrder } from './api'
import { FileLevel } from './details'
import { middleTruncate } from './grouping'
import { fileNav } from './Ledger'
import { formatShortDate, UploaderMark, useBytes, UsedCell, useUploaderName } from './marks'
import { Thumbnail } from './Thumbnail'

const ROW_HEIGHT = 44

/** The columns of the table: choice, name, size, uploader, date, where it is used. */
export const tableColumns = cn(
  'grid grid-cols-[1.75rem_minmax(0,1fr)_4rem_8rem_5.25rem_9.375rem] items-center gap-x-3',
  'max-[1180px]:grid-cols-[1.75rem_minmax(0,1fr)_4.5rem_7.5rem_5.5rem]',
  'max-[820px]:grid-cols-[1.75rem_minmax(0,1fr)]',
)

/** The default direction of a column: names read A to Z, numbers and dates largest first. */
export function defaultOrder(sort: FileSort): SortOrder {
  return sort === 'name' || sort === 'uploader' ? 'asc' : 'desc'
}

interface FileTableProps {
  project: Project
  files: ProjectFile[]
  sort: FileSort
  order: SortOrder
  onSort: (sort: FileSort, order: SortOrder) => void
  focus: string | null
  onFocus: (nav: string) => void
  /** The element that scrolls the table: the sheet. */
  scrollElement: HTMLElement | null
  onEndReached?: () => void
  /** Below the rows: how many files and how much. */
  footer?: ReactNode
  /** The choice box of a row, from the selection. */
  check?: (file: ProjectFile) => ReactNode
  /** The box of the header: every file listed. */
  checkAll?: ReactNode
  selected?: ReadonlySet<string>
  /** ⌘ or Ctrl click chooses a row, Shift click the range up to it. */
  onCheck?: (file: ProjectFile, range: boolean) => void
  onOpen?: (file: ProjectFile) => void
  /** Changes each time the keyboard moves the focus: its row scrolls into view. */
  moved?: number
}

/**
 * Every file in one dense table, as a file manager lists them: a real preview,
 * who uploaded it, when, and the page it is in. Long lists stay fast: only the
 * rows in view are drawn.
 */
export function FileTable({
  project,
  files,
  sort,
  order,
  onSort,
  focus,
  onFocus,
  scrollElement,
  onEndReached,
  footer,
  check,
  checkAll,
  selected,
  onCheck,
  onOpen,
  moved = 0,
}: FileTableProps) {
  const { t, i18n } = useTranslation('files')
  const bytes = useBytes()
  const name = useUploaderName()
  const listRef = useRef<HTMLDivElement>(null)
  const [offset, setOffset] = useState(0)

  // The rows start below the strip and the bar, in the sheet's scrolling column.
  useLayoutEffect(() => {
    const list = listRef.current
    if (!list || !scrollElement) return
    const measure = () => {
      const top =
        list.getBoundingClientRect().top -
        scrollElement.getBoundingClientRect().top +
        scrollElement.scrollTop
      setOffset((current) => (Math.abs(current - top) < 1 ? current : top))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(scrollElement.firstElementChild ?? scrollElement)
    return () => observer.disconnect()
  }, [scrollElement])

  // eslint-disable-next-line react-hooks/incompatible-library -- the table re-renders on scroll anyway
  const virtualizer = useVirtualizer({
    count: files.length,
    getScrollElement: () => scrollElement,
    estimateSize: () => ROW_HEIGHT,
    overscan: 14,
    scrollMargin: offset,
    getItemKey: (index) => files[index]?.id ?? index,
  })
  const rows = virtualizer.getVirtualItems()
  const last = rows.at(-1)?.index ?? -1
  const reachedEnd = files.length > 0 && last >= files.length - 10

  // Where the keyboard lands stays in view: a drawn row scrolls the least it can,
  // one not drawn yet is brought to the middle first.
  const focusIndex = files.findIndex((file) => fileNav(file.id) === focus)
  useLayoutEffect(() => {
    if (!moved || focusIndex < 0) return
    const row = document.getElementById(`files-${focus}`)
    if (row) row.scrollIntoView({ block: 'nearest' })
    else virtualizer.scrollToIndex(focusIndex, { align: 'center' })
    // Only a move of the keyboard scrolls; a click leaves the table where it is.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [moved])

  useLayoutEffect(() => {
    if (reachedEnd) onEndReached?.()
  }, [reachedEnd, onEndReached])

  const column = (key: FileSort, label: string, end = false) => {
    const on = sort === key
    return (
      <span
        role="columnheader"
        aria-sort={on ? (order === 'asc' ? 'ascending' : 'descending') : 'none'}
        className={cn('min-w-0', end && 'justify-self-end')}
      >
        <button
          type="button"
          onClick={() => onSort(key, on ? (order === 'asc' ? 'desc' : 'asc') : defaultOrder(key))}
          className={cn(
            'inline-flex h-6 cursor-pointer items-center gap-1 rounded-xs text-xs font-medium whitespace-nowrap transition-colors hover:text-fg focus-visible:shadow-focus focus-visible:outline-none',
            on ? 'text-fg' : 'text-fg-subtle',
          )}
        >
          {label}
          {on ? (
            <ArrowDown
              aria-hidden
              className={cn(
                iconSm,
                'size-3 transition-transform duration-(--duration-fast)',
                order === 'asc' && 'rotate-180',
              )}
            />
          ) : null}
        </button>
      </span>
    )
  }

  return (
    <div
      role="grid"
      tabIndex={0}
      data-files-list
      data-files-surface
      aria-label={t('library.table.label')}
      aria-rowcount={files.length + 1}
      aria-activedescendant={focus ? `files-${focus}` : undefined}
      className="outline-none"
    >
      <div
        role="row"
        className={cn(
          tableColumns,
          'sticky top-[calc(var(--topbar-height)+var(--files-bar,53px))] z-2 h-8.5 border-b border-border bg-surface pr-4 pl-2',
        )}
      >
        <span
          role="columnheader"
          aria-label={t('library.table.choose')}
          className="grid place-items-center"
        >
          {checkAll}
        </span>
        {column('name', t('library.table.name'))}
        <span className="contents max-[820px]:hidden">
          {column('size', t('library.table.size'), true)}
          {column('uploader', t('library.table.uploader'))}
          {column('date', t('library.table.date'))}
        </span>
        <span className="contents max-[1180px]:hidden">
          {column('used', t('library.table.used'))}
        </span>
      </div>
      <div
        ref={listRef}
        role="rowgroup"
        className="relative"
        style={{ height: virtualizer.getTotalSize() }}
      >
        {rows.map((row) => {
          const file = files[row.index]
          if (!file) return null
          const nav = fileNav(file.id)
          const focused = focus === nav
          const chosen = selected?.has(file.id) ?? false
          return (
            <div
              key={row.key}
              role="row"
              aria-rowindex={row.index + 2}
              aria-selected={chosen}
              data-focused={focused || undefined}
              data-nav={nav}
              data-file={file.id}
              id={`files-${nav}`}
              onClick={(event) => {
                onFocus(nav)
                if (event.metaKey || event.ctrlKey || event.shiftKey)
                  onCheck?.(file, event.shiftKey)
              }}
              onDoubleClick={() => onOpen?.(file)}
              style={{ transform: `translateY(${row.start - virtualizer.options.scrollMargin}px)` }}
              className={cn(
                tableColumns,
                'group/row absolute inset-x-0 top-0 h-11 cursor-default rounded-sm pr-4 pl-2 text-sm',
                'scroll-mt-[calc(var(--files-bar,53px)+3rem)] scroll-mb-24',
                'transition-colors duration-(--duration-fast) hover:bg-subtle',
                focused &&
                  'bg-subtle before:absolute before:top-2.5 before:bottom-2.5 before:left-0 before:w-0.5 before:rounded-full before:bg-secondary',
                chosen && 'bg-secondary-soft hover:bg-secondary-soft',
              )}
            >
              <span role="gridcell" className="grid place-items-center">
                {check?.(file)}
              </span>
              <span role="gridcell" className="flex min-w-0 items-center gap-2.5">
                <span className="block h-6.75 w-9 shrink-0 overflow-hidden rounded-xs bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)]">
                  <Thumbnail file={file} size="row" />
                </span>
                <span className="min-w-0">
                  <span className="block truncate font-medium" title={file.name}>
                    {middleTruncate(file.name, 48)}
                  </span>
                  <span className="hidden truncate text-xs text-fg-subtle max-[820px]:block">
                    {[bytes(file.size_bytes), formatShortDate(file.created_at, i18n.language)].join(
                      ' · ',
                    )}
                  </span>
                </span>
                {file.level_rank !== project.default_level_rank ? (
                  <FileLevel rank={file.level_rank} className="shrink-0" />
                ) : null}
              </span>
              <span
                role="gridcell"
                className="justify-self-end text-fg-muted tabular-nums max-[820px]:hidden"
              >
                {bytes(file.size_bytes)}
              </span>
              <span
                role="gridcell"
                className="flex min-w-0 items-center gap-1.75 text-fg-muted max-[820px]:hidden"
              >
                <UploaderMark uploader={file.uploader} />
                <span className="truncate">{name(file.uploader)}</span>
              </span>
              <span
                role="gridcell"
                className="whitespace-nowrap text-fg-muted tabular-nums max-[820px]:hidden"
              >
                {formatShortDate(file.created_at, i18n.language)}
              </span>
              <span role="gridcell" className="min-w-0 max-[1180px]:hidden">
                <UsedCell file={file} />
              </span>
            </div>
          )
        })}
      </div>
      {footer}
    </div>
  )
}

/** Rows in the shape of the table while it loads, so nothing jumps when they arrive. */
export function FileTableSkeleton() {
  return (
    <div aria-hidden className="pt-9">
      {Array.from({ length: 10 }, (_, index) => (
        <div key={index} className={cn(tableColumns, 'h-11 pr-4 pl-2')}>
          <span />
          <span className="flex items-center gap-2.5">
            <Skeleton className="h-6.75 w-9" />
            <Skeleton style={{ width: `${40 + ((index * 17) % 40)}%` }} />
          </span>
          <Skeleton className="w-12 justify-self-end max-[820px]:hidden" />
          <Skeleton className="w-22 max-[820px]:hidden" />
          <Skeleton className="w-14 max-[820px]:hidden" />
          <Skeleton className="w-27 max-[1180px]:hidden" />
        </div>
      ))}
    </div>
  )
}
