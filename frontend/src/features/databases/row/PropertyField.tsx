import { useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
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

interface PropertyFieldProps {
  prop: Property
  value: unknown
  editable: boolean
  rowLevel: number
  row?: Pick<Row, 'id' | 'project_id'> & Partial<Pick<Row, 'created_by_agent' | 'updated_by_agent'>>
  getCurrentValue?: () => unknown
  onChange: (display: unknown) => void
  onOpenRelation?: (row: RelationValue) => void
}

/** One property of a row as a labelled field: read it, click or press Enter to change it. */
export function PropertyField({
  prop,
  value,
  editable,
  rowLevel,
  row,
  getCurrentValue = () => value,
  onChange,
  onOpenRelation,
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
    <div className="grid grid-cols-[minmax(7rem,8.75rem)_minmax(0,1fr)] items-start">
      <div
        id={labelId}
        className="flex h-8 min-w-0 items-center gap-1.5 pr-2 text-sm text-fg-subtle"
      >
        <TypeIcon type={prop.type} />
        <span className="truncate">{prop.name}</span>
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
