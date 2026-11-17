import { FileText } from 'lucide-react'
import { memo } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { CellDisplay } from '../components/CellDisplay'
import { ListSkeleton, Sections } from '../components/Sections'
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
  const { visible } = useViewControls()
  const properties = visible.filter((prop) => prop.type !== 'title')
  return (
    <div data-list-root="" className="pt-1">
      <Sections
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
  const { cells, openRow } = useDatabaseContext()
  return (
    <li className="border-b border-border [contain-intrinsic-size:auto_40px] [content-visibility:auto]">
      <div
        role="button"
        tabIndex={0}
        data-list-item=""
        onClick={(event) => {
          if (!(event.target as HTMLElement).closest('a,button')) openRow(row)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            openRow(row)
          }
        }}
        className="flex min-h-10 cursor-pointer items-center gap-3 px-4 py-1.5 text-sm outline-offset-[-2px] transition-colors duration-(--duration-fast) hover:bg-subtle sm:px-2"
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
        <span className="hidden min-w-0 shrink items-center justify-end gap-3 overflow-hidden sm:flex">
          {properties.map((prop) => {
            const value = cellValue(row, prop)
            if (isEmptyValue(value) || value === false) return null
            return (
              <span
                key={prop.id}
                title={prop.name}
                className="flex max-w-56 min-w-0 items-center text-xs"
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
