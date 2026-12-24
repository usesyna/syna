import { useMutation, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Button } from '@/components/ui/Button'
import { timeAgo } from '@/features/pages/time'
import { useToast } from '@/lib/toast'
import { databaseKeys, invalidateRows } from '../api'
import type { Database } from '../model/types'
import { sourceName, useItemTypeName } from '../synced'

/** What a synced database follows, how fresh it is, and the way to stop. */
export function SyncedSource({ database, canEdit }: { database: Database; canEdit: boolean }) {
  const { t, i18n } = useTranslation('databases')
  const client = useQueryClient()
  const notify = useToast()
  const typeName = useItemTypeName()
  const [asking, setAsking] = useState(false)
  const stop = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/databases/{database_id}/source', {
          params: { path: { database_id: database.id } },
        }),
      ),
    onSuccess: (now) => {
      client.setQueryData(databaseKeys.detail(now.id), now)
    },
    onError: (error) =>
      notify({ title: t('synced.stopFailed'), description: errorMessage(error), tone: 'error' }),
  })
  const source = database.source
  // The rows of the first import may land while no live event is heard.
  const syncedAt = source?.synced_at
  const shownAt = useRef(syncedAt)
  useEffect(() => {
    if (shownAt.current === syncedAt) return
    shownAt.current = syncedAt
    void invalidateRows(client, database.id)
  }, [client, database.id, syncedAt])
  if (!source) return null
  const Icon = source.problem ? TriangleAlert : RefreshCw
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-fg-subtle">
      <Icon aria-hidden className="size-3.5 shrink-0" />
      <span>
        {t('synced.from', {
          source: sourceName(source),
          types: source.item_types.map(typeName).join(', '),
        })}
      </span>
      <span>
        {source.problem
          ? t(`synced.problem.${source.problem as 'access' | 'moved' | 'removed'}`)
          : source.synced_at
            ? t('synced.at', { when: timeAgo(source.synced_at, i18n.language) })
            : t('synced.first')}
      </span>
      {source.above_level ? <span>{t('synced.above', { count: source.above_level })}</span> : null}
      {source.full ? <span>{t('synced.full')}</span> : null}
      {canEdit ? (
        <Button size="xs" variant="ghost" loading={stop.isPending} onClick={() => setAsking(true)}>
          {t('synced.stop')}
        </Button>
      ) : null}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('synced.stopTitle')}
        confirmLabel={t('synced.stop')}
        onConfirm={() => {
          setAsking(false)
          stop.mutate()
        }}
      >
        <p>{t('synced.stopHelp')}</p>
      </ConfirmDialog>
    </div>
  )
}
