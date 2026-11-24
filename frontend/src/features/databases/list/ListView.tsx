import { FileText } from 'lucide-react'
import { memo, useRef } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { RowButton } from '../automation/RowButton'
import { CellDisplay } from '../components/CellDisplay'
import { ListSkeleton, Sections } from '../components/Sections'
import { SubpagesCell } from '../components/SubpagesCell'
import { useDatabaseContext } from '../context'
import type { Property, Row } from '../model/types'
import { cellValue, isEmptyValue } from '../model/values'
import { useViewControls } from '../viewContext'

/** Moves focus between the items of a list with the arrows. */
function onListKey(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  const items = Array.from(
    event.currentTarget
      .closest('[data-list-root]')
      ?.querySelectorAll<HTMLElement>('[data-list-item]') ?? [],
  )
  const index = items.indexOf(event.target as HTMLElement)
  const next = items[index + (event.key === 'ArrowDown' ? 1 : -1)]
  if (next) {
    event.preventDefault()
    next.focus()
  }
}

/** The list layout: one dense line per row, its chosen properties on the right. */
export function ListView() {
  const { visible, view } = useViewControls()
  const root = useRef<HTMLDivElement>(null)
  const focusRow = (index: number) => {
    root.current?.querySelectorAll<HTMLElement>('[data-list-item]')[index]?.focus()
  }
  const properties = visible.filter((prop) => prop.type !== 'title')
  return (
    <div ref={root} data-list-root="" className="pt-1">
      <Sections
        focusRow={view.layout === 'list' ? focusRow : undefined}
        skeleton={<ListSkeleton />}
        render={(rows) => (
          <ul className="border-t border-border" onKeyDown={onListKey}>
            {rows.map((row) => (
              <ListItem key={row.id} row={row} properties={properties} />
            ))}
          </ul>
        )}
      />
    </div>
  )
}

const ListItem = memo(function ListItem({ row, properties }: { row: Row; properties: Property[] }) {
  const { t } = useTranslation('databases')
  const { canEdit, cells, openRow } = useDatabaseContext()
  return (
    <li className="border-b border-border [contain-intrinsic-size:auto_40px] [content-visibility:auto]">
      <div
        role="button"
        tabIndex={0}
        data-list-item=""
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
        className="group/list flex min-h-10 cursor-pointer items-center gap-3 px-4 py-1.5 text-sm outline-offset-[-2px] transition-colors duration-(--duration-fast) hover:bg-subtle sm:px-2"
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
