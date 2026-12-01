import { ArrowDown, ArrowUp, TriangleAlert, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { useCanEditView, useDatabaseContext } from '../context'
import { countLeaves, filterNeedsRepair } from '../model/filters'
import { hasIncompleteRepair, isAdhocEmpty, needsFilterReview } from '../model/viewState'
import { useViewControls } from '../viewContext'

/**
 * Says when the view shows unsaved changes (they live in the link only) and
 * offers to keep them for everyone, or to go back to the saved view.
 */
export function AdhocBar() {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const canEdit = useCanEditView()
  const controls = useViewControls()
  const { adhoc, config } = controls
  const nameOf = (id: string) => database.properties.find((prop) => prop.id === id)?.name ?? '?'
  const sorts = config.sorts
  const filters = countLeaves(config.filter)
  const changed = !isAdhocEmpty(adhoc)
  const suspended = canEdit && filterNeedsRepair(controls.saved.filter)
  const incomplete = suspended && hasIncompleteRepair(controls.saved, adhoc)
  const review = canEdit && needsFilterReview(adhoc)

  if (!suspended && !changed && !sorts.length && !filters) return null

  return (
    <div
      className="flex min-h-9 flex-wrap items-center gap-1.5 border-t border-border py-1.5 text-xs"
      role="status"
      aria-atomic={false}
    >
      {suspended ? (
        <div
          className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-sm bg-warning-soft px-2 py-1 text-warning-text"
          role="alert"
        >
          <TriangleAlert aria-hidden className="size-3.5 shrink-0" />
          <span className="flex-1">{t('filter.suspended')}</span>
          <Button
            size="xs"
            variant="ghost"
            disabled={controls.filterSavePending}
            onClick={() => controls.setFilterOpen(true)}
          >
            {t('filter.repair')}
          </Button>
        </div>
      ) : null}
      {sorts.map((sort, index) => {
        const Arrow = sort.direction === 'ascending' ? ArrowUp : ArrowDown
        return (
          <span
            key={`${sort.property}-${index}`}
            className="inline-flex h-6 items-center gap-1 rounded-sm border border-border-strong bg-surface pr-1 pl-2 font-medium text-fg-muted"
          >
            <Arrow aria-hidden className="size-3" />
            {nameOf(sort.property)}
            <button
              type="button"
              aria-label={t('sort.removeNamed', { name: nameOf(sort.property) })}
              onClick={() => controls.setSorts(sorts.filter((_, i) => i !== index))}
              className="grid size-4 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
            >
              <X aria-hidden className="size-3" />
            </button>
          </span>
        )
      })}
      {filters ? (
        <span className="inline-flex h-6 items-center gap-1 rounded-sm border border-border-strong bg-surface pr-1 pl-2 font-medium text-fg-muted">
          {t('filter.count', { count: filters })}
          <button
            type="button"
            aria-label={t('filter.clear')}
            disabled={controls.filterSavePending}
            onClick={() => controls.setFilter(null)}
            className="grid size-4 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
          >
            <X aria-hidden className="size-3" />
          </button>
        </span>
      ) : null}
      {changed ? (
        <>
          <span className="ml-auto text-fg-subtle">
            {t(
              review
                ? 'filter.reviewBeforeSaving'
                : incomplete
                  ? 'filter.completeRepair'
                  : 'adhoc.unsaved',
            )}
          </span>
          <Button
            size="xs"
            variant="ghost"
            disabled={controls.filterSavePending}
            onClick={() => controls.setAdhoc(RESET)}
          >
            {t('adhoc.reset')}
          </Button>
          {canEdit ? (
            <Button
              size="xs"
              variant="secondary"
              disabled={incomplete || review || controls.filterSavePending}
              onClick={controls.saveAdhoc}
            >
              {t('adhoc.save')}
            </Button>
          ) : null}
        </>
      ) : null}
    </div>
  )
}

/** The unsaved changes set back to the saved values, so that they drop out of the link. */
const RESET = { filter: undefined, sorts: undefined, group_by: undefined }
