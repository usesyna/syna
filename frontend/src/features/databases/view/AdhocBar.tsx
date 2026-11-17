import { ArrowDown, ArrowUp, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { useDatabaseContext } from '../context'
import { countLeaves, toApiFilter } from '../model/filters'
import { isAdhocEmpty } from '../model/viewState'
import { useViewControls } from '../viewContext'

/**
 * Says when the view shows unsaved changes (they live in the link only) and
 * offers to keep them for everyone, or to go back to the saved view.
 */
export function AdhocBar() {
  const { t } = useTranslation('databases')
  const { canEdit, actions, database } = useDatabaseContext()
  const controls = useViewControls()
  const { adhoc, config, view } = controls
  const nameOf = (id: string) => database.properties.find((prop) => prop.id === id)?.name ?? '?'
  const sorts = config.sorts
  const filters = countLeaves(config.filter)
  const changed = !isAdhocEmpty(adhoc)

  if (!changed && !sorts.length && !filters) return null

  return (
    <div
      className="flex min-h-9 flex-wrap items-center gap-1.5 border-t border-border py-1.5 text-xs"
      aria-live="polite"
    >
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
            onClick={() => controls.setFilter(null)}
            className="grid size-4 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
          >
            <X aria-hidden className="size-3" />
          </button>
        </span>
      ) : null}
      {changed ? (
        <>
          <span className="ml-auto text-fg-subtle">{t('adhoc.unsaved')}</span>
          <Button size="xs" variant="ghost" onClick={() => controls.setAdhoc(RESET)}>
            {t('adhoc.reset')}
          </Button>
          {canEdit ? (
            <Button
              size="xs"
              variant="secondary"
              onClick={() => {
                void actions.updateView(view.id, {
                  config: {
                    ...(adhoc.filter !== undefined ? { filter: toApiFilter(adhoc.filter) } : {}),
                    ...(adhoc.sorts !== undefined ? { sorts: adhoc.sorts } : {}),
                    ...(adhoc.group_by !== undefined ? { group_by: adhoc.group_by } : {}),
                  },
                })
                controls.setAdhoc(RESET)
              }}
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
