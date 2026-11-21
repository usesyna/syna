import { Plus, TriangleAlert } from 'lucide-react'
import { useId, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'
import { CellDisplay } from '../components/CellDisplay'
import type { CellSource, PasteCell, PasteIssue } from '../model/spreadsheet'
import type { Property, Row } from '../model/types'
import type { PasteContext } from '../model/values'

export interface PastePlan {
  inputs: CellSource[]
  rows: Row[]
  props: Property[]
  accepted: PasteCell[]
  issues: PasteIssue[]
  newRows: number[]
  existingRows: number
  rowCount: number
  defaults: Record<string, unknown>
  anchor: HTMLElement | null
}

export function PastePopover({
  plan,
  confirmation,
  onClose,
}: {
  plan: Pick<PastePlan, 'anchor' | 'issues'>
  confirmation?: {
    plan: PastePlan
    apply: (append: boolean) => void
  }
  onClose: () => void
}) {
  const { t } = useTranslation('databases')
  const title = useId()
  const anchor = useMemo(() => ({ current: plan.anchor }), [plan.anchor])
  const onApply = confirmation?.apply
  return (
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={anchor} />
      <PopoverContent
        aria-labelledby={title}
        className="w-88"
        onCloseAutoFocus={(event) => event.preventDefault()}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && onApply && event.target === event.currentTarget) {
            event.preventDefault()
            onApply(true)
          }
        }}
      >
        <h2 id={title} className="font-display text-base font-semibold">
          {confirmation
            ? t('spreadsheet.pasteRows', { count: confirmation.plan.rowCount })
            : t('spreadsheet.skipped', { count: plan.issues.length })}
        </h2>
        {confirmation ? (
          <p className="mt-1 text-fg-muted">
            {t('spreadsheet.pasteDescription', {
              count: confirmation.plan.newRows.length,
              existing: confirmation.plan.existingRows,
            })}
          </p>
        ) : null}
        {plan.issues.length ? (
          <ul className="mt-2 grid max-h-44 gap-2 overflow-auto rounded-md bg-muted/50 p-2 text-xs">
            {plan.issues.map(({ row, col, prop, reason }) => (
              <li key={`${row}:${col}`} className="flex gap-2">
                <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-warning-text" />
                <span>
                  <strong className="block font-semibold">
                    {t('spreadsheet.issueCell', { row: row + 1, name: prop.name })}
                  </strong>
                  <span className="text-fg-muted">
                    {t(`spreadsheet.issue.${reason}`, { type: t(`types.${prop.type}`) })}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        {confirmation ? (
          <div className="mt-3 flex flex-wrap gap-1">
            <Button size="sm" variant="primary" autoFocus onClick={() => confirmation.apply(true)}>
              {t('spreadsheet.appendAndPaste', { count: confirmation.plan.newRows.length })}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => confirmation.apply(false)}>
              {t('spreadsheet.pasteExisting')}
            </Button>
          </div>
        ) : null}
      </PopoverContent>
    </Popover>
  )
}

export function PasteGhostRows({
  plan,
  template,
  width,
  cells,
}: {
  plan: PastePlan
  template: string
  width: number
  cells: PasteContext
}) {
  const { t } = useTranslation('databases')
  const previewRows = plan.newRows.slice(0, 20)
  const newCells = new Map(
    plan.accepted
      .filter((cell) => cell.row >= plan.rows.length)
      .map((cell) => [`${cell.row}:${cell.col}`, cell.value]),
  )
  const issues = new Set(plan.issues.map((cell) => `${cell.row}:${cell.col}`))
  return (
    <div aria-hidden className="pointer-events-none select-none" data-paste-preview="">
      {previewRows.map((index) => (
        <div
          key={index}
          className="grid h-9 items-stretch border-b border-dashed border-border bg-subtle text-fg-subtle"
          style={{ gridTemplateColumns: template, width, minWidth: '100%' }}
        >
          <span className="sticky left-0 grid place-items-center bg-subtle">
            <Plus className="size-3.5" />
          </span>
          {plan.props.map((prop, col) => {
            const key = `${index}:${col}`
            const targeted = newCells.has(key)
            return (
              <div
                key={prop.id}
                className={cn(
                  'flex min-w-0 items-center overflow-hidden border-r border-border px-2',
                  targeted && 'bg-secondary-soft/60',
                )}
              >
                {issues.has(key) ? (
                  <TriangleAlert className="size-4 text-warning-text" />
                ) : targeted ? (
                  <CellDisplay prop={prop} value={newCells.get(key)} ctx={cells} />
                ) : null}
              </div>
            )
          })}
        </div>
      ))}
      {plan.newRows.length > previewRows.length ? (
        <p className="sticky left-0 w-fit px-2 py-1 text-xs text-fg-subtle">
          {t('spreadsheet.previewMore', { count: plan.newRows.length - previewRows.length })}
        </p>
      ) : null}
    </div>
  )
}
