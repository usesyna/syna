import { FileText } from 'lucide-react'
import { memo, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { RowButton } from '../automation/RowButton'
import { CellDisplay } from '../components/CellDisplay'
import { ListSkeleton, Sections } from '../components/Sections'
import { SubpagesCell } from '../components/SubpagesCell'
import { useVirtualRows } from '../components/useVirtualRows'
import { tintOf } from '../components/look'
import { useDatabaseContext } from '../context'
import type { Property, Row } from '../model/types'
import { cellValue, isEmptyValue, rowAgent } from '../model/values'
import { RevealRowContext } from '../row/navigation'
import { useViewControls } from '../viewContext'

const ROW_HEIGHT = 41

/** The list layout: one dense line per row, its chosen properties on the right. */
export function ListView({ scroller }: { scroller: HTMLElement | null }) {
  const { visible, view } = useViewControls()
  const properties = useMemo(() => visible.filter((prop) => prop.type !== 'title'), [visible])
  return (
    <div data-list-root="" className="pt-1">
      <Sections
        list={view.layout === 'list'}
        skeleton={<ListSkeleton />}
        render={(rows, key, registerFocus, order) => (
          <ListRows
            key={key}
            rows={rows}
            properties={properties}
            scroller={scroller}
            registerFocus={registerFocus}
            order={order}
          />
        )}
      />
    </div>
  )
}

const ListRows = memo(function ListRows({
  rows,
  properties,
  scroller,
  registerFocus,
  order,
}: {
  rows: Row[]
  properties: Property[]
  scroller: HTMLElement | null
  order: number
  registerFocus: (focus: (index: number) => void) => () => void
}) {
  const reveal = useContext(RevealRowContext)
  const [focused, setFocused] = useState<string>()
  const pendingFocus = useRef<number | null>(null)
  const keepIndex = focused ? rows.findIndex((row) => row.id === focused) : -1
  const { bodyRef, virtualizer, items, height, scrollMargin } = useVirtualRows<
    HTMLUListElement,
    HTMLLIElement
  >({
    scroller,
    rows,
    rowHeight: ROW_HEIGHT,
    positionKey: order,
    keepIndex,
  })
  const itemAt = useCallback(
    (index: number) => bodyRef.current?.querySelector<HTMLElement>(`[data-list-index="${index}"]`),
    [bodyRef],
  )
  const focusRow = useCallback(
    (index: number) => {
      if (index < 0 || index >= rows.length) return
      const item = itemAt(index)
      if (item) item.focus()
      else {
        pendingFocus.current = index
        virtualizer.scrollToIndex(index, { align: 'auto' })
      }
    },
    [itemAt, rows.length, virtualizer],
  )
  useLayoutEffect(() => registerFocus(focusRow), [registerFocus, focusRow])
  useLayoutEffect(() => {
    if (pendingFocus.current === null) return
    const item = itemAt(pendingFocus.current)
    if (item) {
      pendingFocus.current = null
      item.focus()
    }
  })
  const revealIndex = reveal ? rows.findIndex((row) => row.id === reveal.id) : -1
  useLayoutEffect(() => {
    if (revealIndex < 0 || !scroller) return
    if (reveal?.restoreFocus) focusRow(revealIndex)
    else virtualizer.scrollToIndex(revealIndex, { align: 'auto' })
  }, [reveal, revealIndex, scroller, focusRow, virtualizer])

  function onListKey(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const item = event.target as HTMLElement
    if (item.dataset.listIndex === undefined) return
    const step = event.key === 'ArrowDown' ? 1 : -1
    const index = Number(item.dataset.listIndex) + step
    if (index >= 0 && index < rows.length) {
      event.preventDefault()
      focusRow(index)
      return
    }
    const items = Array.from(
      item.closest('[data-list-root]')?.querySelectorAll<HTMLElement>('[data-list-item]') ?? [],
    )
    const next = items[items.indexOf(item) + step]
    if (next) {
      event.preventDefault()
      next.focus()
    }
  }

  return (
    <ul
      ref={bodyRef}
      className="relative border-t border-border [overflow-anchor:none]"
      style={{ height: height + 1 }}
      onKeyDown={onListKey}
      onFocus={(event) =>
        setFocused(
          (event.target as HTMLElement).closest<HTMLElement>('[data-list-item]')?.dataset
            .databaseRowId,
        )
      }
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setFocused(undefined)
      }}
    >
      {items.map(({ index, start }) => (
        <ListItem
          key={rows[index]!.id}
          row={rows[index]!}
          properties={properties}
          index={index}
          top={start - scrollMargin}
          measureRow={virtualizer.measureElement}
        />
      ))}
    </ul>
  )
})

const ListItem = memo(function ListItem({
  row,
  properties,
  index,
  top,
  measureRow,
}: {
  row: Row
  properties: Property[]
  index: number
  top: number
  measureRow: (element: HTMLLIElement | null) => void
}) {
  const { t } = useTranslation('databases')
  const { canEdit, cells, openRow } = useDatabaseContext()
  return (
    <li
      ref={measureRow}
      data-index={index}
      className="absolute inset-x-0 top-0 border-b border-border"
      style={{ transform: `translateY(${top}px)` }}
    >
      <div
        role="button"
        tabIndex={0}
        data-list-item=""
        data-list-index={index}
        data-database-row-id={row.id}
        onClick={(event) => {
          if (!(event.target as HTMLElement).closest('a,button')) openRow(row)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            openRow(row)
          }
        }}
        className={cn(
          'group/list flex min-h-10 cursor-pointer items-center gap-3 px-4 py-1.5 text-sm outline-offset-[-2px] transition-colors duration-(--duration-fast) sm:px-2',
          tintOf(row, 'row') ?? 'hover:bg-subtle',
        )}
      >
        {row.icon ? (
          <span aria-hidden className="w-4 shrink-0 text-center">
            {row.icon}
          </span>
        ) : (
          <FileText aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        )}
        <span
          className={
            row.title
              ? 'min-w-0 flex-1 truncate font-medium'
              : 'min-w-0 flex-1 truncate text-fg-subtle'
          }
        >
          {row.title || t('untitled')}
        </span>
        <span className="flex min-w-0 shrink items-center justify-end gap-3 overflow-hidden">
          {properties.map((prop) => {
            const value = cellValue(row, prop)
            if (prop.type === 'button' && canEdit)
              return <RowButton key={prop.id} rowId={row.id} property={prop} enabled />
            if (prop.type === 'sub_pages') {
              return canEdit || !isEmptyValue(value) ? (
                <span key={prop.id} className="flex max-w-64 min-w-0 items-center">
                  <SubpagesCell row={row} value={value} />
                </span>
              ) : null
            }
            if (isEmptyValue(value) || value === false) return null
            return (
              <span
                key={prop.id}
                title={prop.name}
                className="hidden max-w-56 min-w-0 items-center text-xs sm:flex"
              >
                <CellDisplay
                  prop={prop}
                  value={value}
                  ctx={cells}
                  agent={rowAgent(row, prop)}
                  onOpenRelation={(target) => openRow(target, 'page')}
                />
              </span>
            )
          })}
        </span>
      </div>
    </li>
  )
})
