import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { CalculationCell } from '../components/CalculationCell'
import { useDatabaseContext } from '../context'
import { usableCalculations, withCalculation } from '../model/calculations'
import type { CalculationResult } from '../model/calculations'
import type { Property } from '../model/types'
import { useViewControls } from '../viewContext'

interface ColumnBox {
  prop: Property
  width: number
}

/**
 * The quiet row under the rows of a table, or of a group: each column offers
 * "Calculate", and shows the function chosen with its value. The choice is
 * kept in the view; readers see the values and cannot change them.
 */
export function CalculationsRow({
  columns,
  template,
  width,
  results,
  loading,
  gutter,
}: {
  columns: ColumnBox[]
  template: string
  width: number
  /** The results for these rows, one per column with a calculation. */
  results: CalculationResult[] | undefined
  loading: boolean
  /** The width of the column of checkboxes before the first column. */
  gutter: number
}) {
  const { t } = useTranslation('databases')
  const { canEdit } = useDatabaseContext()
  const controls = useViewControls()
  const saved = controls.saved.calculations
  const chosen = useMemo(
    () =>
      usableCalculations(
        controls.config.calculations,
        columns.map((column) => column.prop),
      ),
    [controls.config.calculations, columns],
  )
  const any = columns.some((column) => chosen[column.prop.id])
  // Nothing chosen and nothing to choose: no row.
  if (!any && !canEdit) return null
  return (
    <div
      role="row"
      aria-label={t('calc.row')}
      className="group/calc grid h-8 border-b border-border text-xs"
      style={{ gridTemplateColumns: template, width, minWidth: '100%' }}
    >
      <div role="presentation" className="sticky left-0 z-10 bg-surface" />
      {columns.map((column, index) => (
        <div
          key={column.prop.id}
          role="gridcell"
          className={cn(
            'min-w-0 border-r border-border bg-surface',
            index === 0 && 'sticky z-10 shadow-[1px_0_0_var(--color-border)]',
          )}
          style={index === 0 ? { left: gutter } : undefined}
        >
          <CalculationCell
            prop={column.prop}
            fn={chosen[column.prop.id]}
            result={results?.find((result) => result.property === column.prop.id)}
            loading={loading}
            canEdit={canEdit}
            onChoose={(fn) =>
              controls.saveConfig({ calculations: withCalculation(saved, column.prop.id, fn) })
            }
          />
        </div>
      ))}
    </div>
  )
}
