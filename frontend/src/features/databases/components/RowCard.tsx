import { FileText } from 'lucide-react'
import { forwardRef, memo } from 'react'
import type { HTMLAttributes, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { useDatabaseContext } from '../context'
import type { Property, Row } from '../model/types'
import { cellValue, isEmptyValue, rowAgent } from '../model/values'
import { RowButton } from '../automation/RowButton'
import { CellDisplay } from './CellDisplay'
import { tintOf } from './look'
import { SubpagesCell } from './SubpagesCell'

// A bare number says nothing on a card: these values come with the name of their property.
const NAMED = new Set<Property['type']>(['number', 'rollup', 'formula'])

interface RowCardProps extends HTMLAttributes<HTMLDivElement> {
  row: Row
  /** Properties shown under the title, when the row has a value for them. */
  properties: Property[]
  cover?: ReactNode
  dense?: boolean
  /** Without a cover, the title is set large and leads the card. */
  display?: boolean
}

/** A row as a card: board columns and the gallery. */
export const RowCard = memo(
  forwardRef<HTMLDivElement, RowCardProps>(function RowCard(
    { row, properties, cover, dense = false, display = false, className, ...props },
    ref,
  ) {
    const { t } = useTranslation('databases')
    const { canEdit, cells, openRow } = useDatabaseContext()
    const shown = properties.filter(
      (prop) =>
        prop.type !== 'title' &&
        (((prop.type === 'sub_pages' || prop.type === 'button') && canEdit) ||
          (!isEmptyValue(cellValue(row, prop)) && cellValue(row, prop) !== false)),
    )
    return (
      <div
        ref={ref}
        className={cn(
          'group/card relative overflow-hidden rounded-md border border-border bg-surface text-sm shadow-control',
          'transition-[border-color,box-shadow,opacity] duration-(--duration-fast) ease-out hover:border-border-strong',
          tintOf(row, 'row'),
          className,
        )}
        {...props}
      >
        {cover}
        <div className={cn('grid gap-1.5', dense ? 'px-2.5 py-2' : 'px-3 py-2.5')}>
          <p
            className={cn(
              'flex min-w-0 items-start gap-1.5 leading-snug font-semibold',
              display &&
                'min-h-[3.75rem] pt-1 pb-1 font-display text-xl leading-tight tracking-heading',
            )}
          >
            {row.icon ? (
              <span aria-hidden className="shrink-0">
                {row.icon}
              </span>
            ) : null}
            <span className={cn('min-w-0 break-words', !row.title && 'font-medium text-fg-subtle')}>
              {row.title || t('untitled')}
            </span>
          </p>
          {shown.map((prop) => (
            <div
              key={prop.id}
              className={cn(
                'flex min-h-5 min-w-0 items-center',
                row.colors?.[prop.id] && cn('-mx-1 rounded-xs px-1', tintOf(row, prop.id)),
              )}
              title={prop.name}
            >
              {NAMED.has(prop.type) ? (
                <span className="mr-1.5 shrink-0 text-xs text-fg-subtle">{prop.name}</span>
              ) : null}
              {prop.type === 'button' ? (
                <RowButton rowId={row.id} property={prop} enabled={canEdit} />
              ) : prop.type === 'sub_pages' ? (
                <SubpagesCell row={row} value={cellValue(row, prop)} />
              ) : (
                <CellDisplay
                  prop={prop}
                  value={cellValue(row, prop)}
                  ctx={cells}
                  agent={rowAgent(row, prop)}
                  wrap
                  onOpenRelation={(target) => openRow(target, 'page')}
                  className="text-xs [&]:ml-0"
                />
              )}
            </div>
          ))}
        </div>
      </div>
    )
  }),
)

export function CardIcon() {
  return <FileText aria-hidden className="size-3.5 text-fg-subtle" />
}
