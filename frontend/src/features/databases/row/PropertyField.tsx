import { ChevronDown, ChevronRight, Sparkles } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/cn'
import { RowButton } from '../automation/RowButton'
import { CellDisplay } from '../components/CellDisplay'
import { CellEditor } from '../components/CellEditor'
import { TypeIcon } from '../components/look'
import { SubpagesCell } from '../components/SubpagesCell'
import { useDatabaseContext } from '../context'
import { isEditable } from '../model/types'
import type { Property, RelationValue, Row } from '../model/types'
import { isEmptyValue, rowAgent } from '../model/values'
import type { CellContext } from '../model/values'
import { hasInstructions, useFillProperty } from '../properties/AiPropertyDialog'
import { PropertyLabel } from './PropertyLabel'

/** Longer relations are folded to their first rows. */
const FOLD_RELATION_AFTER = 8
const FOLDED_RELATION_ROWS = 6

interface PropertyFieldProps {
  prop: Property
  value: unknown
  editable: boolean
  rowLevel: number
  /** The row, or the database for a template: what is uploaded has its readers. */
  pageId: string
  row?: Pick<Row, 'id' | 'project_id'> & Partial<Pick<Row, 'created_by_agent' | 'updated_by_agent'>>
  getCurrentValue?: () => unknown
  onChange: (display: unknown) => void
  onOpenRelation?: (row: RelationValue) => void
  /** The label opens a menu of when the pages of the rows show the property. */
  configurable?: boolean
  /** The name stands over the value instead of beside it. */
  above?: boolean
}

/** One property of a row as a labelled field: read it, click or press Enter to change it. */
export function PropertyField({
  prop,
  value,
  editable,
  rowLevel,
  pageId,
  row,
  getCurrentValue = () => value,
  onChange,
  onOpenRelation,
  configurable = false,
  above = false,
}: PropertyFieldProps) {
  const { t } = useTranslation('databases')
  const { cells } = useDatabaseContext()
  const [editing, setEditing] = useState(false)
  const target = useRef<HTMLDivElement>(null)
  const canChange = editable && isEditable(prop) && prop.type !== 'title'
  const labelId = useId()

  function activate() {
    if (!canChange) return
    if (prop.type === 'checkbox') onChange(getCurrentValue() !== true)
    else setEditing(true)
  }

  return (
    <div
      className={cn('grid items-start', !above && 'grid-cols-[minmax(7rem,8.75rem)_minmax(0,1fr)]')}
    >
      <div
        id={configurable ? undefined : labelId}
        className="flex h-8 min-w-0 items-center gap-1.5 pr-2 text-sm text-fg-subtle"
      >
        {configurable ? (
          <PropertyLabel prop={prop} nameId={labelId} />
        ) : (
          <>
            <TypeIcon type={prop.type} />
            <span className="truncate">{prop.name}</span>
          </>
        )}
        {canChange && row && hasInstructions(prop) ? <FillButton row={row} prop={prop} /> : null}
      </div>
      <div
        ref={target}
        role={canChange ? 'button' : undefined}
        tabIndex={canChange ? 0 : undefined}
        aria-labelledby={labelId}
        aria-describedby={canChange && isEmptyValue(value) ? `${labelId}-empty` : undefined}
        onClick={editing ? undefined : activate}
        onKeyDown={(event) => {
          if (editing || event.target !== event.currentTarget) return
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            activate()
          }
        }}
        className={cn(
          'relative flex min-h-8 min-w-0 items-center rounded-sm px-2 py-1 text-sm',
          canChange &&
            'cursor-pointer transition-colors duration-(--duration-fast) hover:bg-subtle',
        )}
      >
        {prop.type === 'button' && row ? (
          <RowButton rowId={row.id} property={prop} enabled={editable} />
        ) : prop.type === 'sub_pages' && row ? (
          <SubpagesCell row={row} value={value} editable={editable} />
        ) : isEmptyValue(value) && prop.type !== 'checkbox' ? (
          <span id={`${labelId}-empty`} className="text-fg-disabled">
            {t('cell.empty')}
          </span>
        ) : (prop.type === 'relation' || prop.type === 'page') &&
          Array.isArray(value) &&
          value.length > FOLD_RELATION_AFTER ? (
          <LongRelation
            key={row?.id}
            prop={prop}
            rows={value as RelationValue[]}
            ctx={cells}
            onOpenRelation={onOpenRelation}
          />
        ) : (
          <CellDisplay
            prop={prop}
            value={value}
            ctx={cells}
            agent={row ? rowAgent(row, prop) : null}
            wrap
            onOpenRelation={onOpenRelation}
            // Values line up with the others here, numbers included: only table columns align right.
            className="ml-0"
          />
        )}
        {editing ? (
          <CellEditor
            prop={prop}
            value={value}
            getCurrentValue={getCurrentValue}
            rowLevel={rowLevel}
            pageId={pageId}
            onChange={(display, options) => {
              onChange(display)
              if (options?.close) {
                setEditing(false)
                target.current?.focus()
              }
            }}
            onClose={() => {
              setEditing(false)
              target.current?.focus()
            }}
            onRestoreFocus={() => target.current?.focus()}
          />
        ) : null}
      </div>
    </div>
  )
}

/** Has the model write the property from what the row says. */
function FillButton({ row, prop }: { row: Pick<Row, 'id'>; prop: Property }) {
  const { t } = useTranslation('databases')
  const fill = useFillProperty(row, prop)
  return (
    <IconButton
      size="sm"
      label={t('ai.fill', { name: prop.name })}
      disabled={fill.isPending}
      icon={
        fill.isPending ? (
          <Spinner className="size-3.5" />
        ) : (
          <Sparkles aria-hidden className="size-3.5" />
        )
      }
      onClick={() => fill.mutate()}
      className="ml-auto shrink-0"
    />
  )
}

/** A relation with many rows: the first ones, one per line, and the rest on request. */
function LongRelation({
  prop,
  rows,
  ctx,
  onOpenRelation,
}: {
  prop: Property
  rows: RelationValue[]
  ctx: CellContext
  onOpenRelation?: (row: RelationValue) => void
}) {
  const { t } = useTranslation('databases')
  const [expanded, setExpanded] = useState(false)
  const Chevron = expanded ? ChevronDown : ChevronRight
  return (
    <div className="grid min-w-0 gap-1.5">
      <CellDisplay
        prop={prop}
        value={expanded ? rows : rows.slice(0, FOLDED_RELATION_ROWS)}
        ctx={ctx}
        wrap
        stacked
        onOpenRelation={onOpenRelation}
      />
      <button
        type="button"
        aria-expanded={expanded}
        onClick={(event) => {
          // The field around it opens the editor on click.
          event.stopPropagation()
          setExpanded(!expanded)
        }}
        className="-ml-1 flex h-6 w-fit cursor-pointer items-center gap-1 rounded-sm px-1 text-xs font-medium text-fg-subtle hover:bg-muted hover:text-fg"
      >
        <Chevron aria-hidden className="size-3.5" />
        {expanded
          ? t('cell.showFewer')
          : t('cell.showOthers', { count: rows.length - FOLDED_RELATION_ROWS })}
      </button>
    </div>
  )
}
