import { useMutation, useQueryClient } from '@tanstack/react-query'
import { History } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { CellDisplay } from '../components/CellDisplay'
import { useDatabaseContext } from '../context'
import { databaseKeys } from '../api'
import { rowAutomationHistoryKey, useRowAutomationHistory } from './api'

type Decision = 'confirm' | 'dismiss' | 'undo'

export function RowAutomationHistory({ rowId }: { rowId: string }) {
  const { t, i18n } = useTranslation('databases')
  const { database, cells } = useDatabaseContext()
  const client = useQueryClient()
  const history = useRowAutomationHistory(rowId)
  const review = useMutation({
    mutationFn: ({ changeId, decision }: { changeId: string; decision: Decision }) =>
      unwrap(
        api.POST('/api/v1/database-rows/{row_id}/automation-history/{change_id}/{decision}', {
          params: { path: { row_id: rowId, change_id: changeId, decision } },
        }),
      ),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: rowAutomationHistoryKey(rowId) })
      void client.invalidateQueries({ queryKey: databaseKeys.row(rowId) })
      void client.invalidateQueries({ queryKey: databaseKeys.rows(database.id) })
    },
  })
  if (!history.data?.length) return null
  const time = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium', timeStyle: 'short' })
  return (
    <details
      className="mt-3 rounded-md border border-border"
      open={history.data.some((change) => change.state === 'pending') || undefined}
    >
      <summary className="cursor-pointer rounded-md px-3 py-2 text-sm font-medium text-fg-muted hover:bg-subtle">
        <History aria-hidden className="me-2 inline size-4" />
        {t('automation.rowHistory')}
      </summary>
      <ul className="divide-y divide-border border-t border-border">
        {history.data.map((change) => {
          const owner = change.owner_id && cells.userName(change.owner_id)
          const props = database.properties.filter((prop) => change.property_ids.includes(prop.id))
          return (
            <li key={change.id} className="grid gap-2 px-3 py-2 text-sm">
              <div className="flex flex-wrap justify-between gap-1">
                <span className="font-medium">{change.rule_name ?? t('automation.rowRule')}</span>
                <time className="text-xs text-fg-subtle" dateTime={change.created_at}>
                  {time.format(new Date(change.created_at))}
                </time>
              </div>
              <p className="text-xs text-fg-subtle">
                {[
                  owner,
                  change.created_row
                    ? t('automation.rowCreated')
                    : props.map((prop) => prop.name).join(', '),
                  t(`automation.rowState.${change.state}`),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
              {props.map(
                (prop) =>
                  Object.hasOwn(change.pending, prop.id) && (
                    <div
                      key={prop.id}
                      className="flex min-w-0 items-center gap-2 rounded-sm border border-dashed border-border-strong px-2 py-1"
                    >
                      <span className="text-xs text-fg-subtle">{prop.name}</span>
                      <CellDisplay prop={prop} ctx={cells} value={change.pending[prop.id]} wrap />
                    </div>
                  ),
              )}
              {change.can_change && (
                <div className="flex flex-wrap gap-1">
                  {(change.state === 'pending'
                    ? (['confirm', 'dismiss'] as const)
                    : (['undo'] as const)
                  ).map((decision) => (
                    <Button
                      key={decision}
                      size="xs"
                      variant={decision === 'confirm' ? 'secondary' : 'ghost'}
                      disabled={review.isPending}
                      onClick={() => review.mutate({ changeId: change.id, decision })}
                    >
                      {t(`automation.review.${decision}`)}
                    </Button>
                  ))}
                </div>
              )}
            </li>
          )
        })}
      </ul>
      {review.error && <FormAlert className="m-2">{errorMessage(review.error)}</FormAlert>}
    </details>
  )
}
