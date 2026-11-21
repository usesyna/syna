import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Capture } from '@/features/capture/api'
import { databaseKeys } from '@/features/databases/api'
import { localDay } from '@/features/home/feed'
import { useSetRead } from '@/features/notifications/api'
import { useToast } from '@/lib/toast'
import type { Entry } from './feed'

type Undo = () => void | Promise<unknown>
export type Action = 'approve' | 'reject' | 'file' | 'done' | 'dismiss' | 'snooze'
export const keyFor = { approve: 'a', reject: 'x', file: 'f', done: 'd', dismiss: 'e', snooze: 's' }

export function actionsFor(item: Entry): Action[] {
  const result: Action[] = []
  if (item.kind === 'review') result.push('approve', 'reject')
  if (item.kind === 'file') result.push('file')
  if (item.kind === 'task' && item.row.status_property && item.row.complete_status)
    result.push('done')
  result.push('dismiss', 'snooze')
  return result
}

export function useInboxActions(hide: (id: string, until?: string) => void) {
  const client = useQueryClient()
  const read = useSetRead()
  const notify = useToast()
  const { t } = useTranslation('inbox')
  const [filing, setFiling] = useState<Capture | null>(null)
  const [undo, setUndo] = useState<Undo | null>(null)
  const mutation = useMutation({
    mutationFn: (op: () => Promise<Undo | void>) => op(),
    onSuccess: (reverse) => setUndo(() => reverse ?? null),
    onError: (error) =>
      notify({ tone: 'error', title: t('failed'), description: errorMessage(error) }),
    onSettled: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ['inbox'] }),
        client.invalidateQueries({ queryKey: ['home'] }),
      ])
    },
  })
  function act(item: Entry, action: Action) {
    if (mutation.isPending || !actionsFor(item).includes(action)) return
    if (action === 'file' && item.kind === 'file') {
      setFiling(item.capture)
    } else if (action === 'snooze' || (action === 'dismiss' && item.kind !== 'people')) {
      const tomorrow = new Date()
      tomorrow.setDate(tomorrow.getDate() + 1)
      hide(item.id, action === 'snooze' ? localDay(tomorrow) : 'dismissed')
      setUndo(() => () => hide(item.id))
    } else if (action === 'dismiss' && item.kind === 'people') {
      mutation.mutate(async () => {
        await read.mutateAsync({ id: item.id, read: true })
        return () => read.mutateAsync({ id: item.id, read: false })
      })
    } else if (action === 'approve' || action === 'reject') {
      mutation.mutate(async () => {
        await unwrap(
          api.POST('/api/v1/memory/items/{item_id}/review', {
            params: { path: { item_id: item.id } },
            body: { decision: action },
          }),
        )
        await client.invalidateQueries({ queryKey: ['memory'] })
      })
    } else if (action === 'done' && item.kind === 'task' && item.row.status_property) {
      const prop = item.row.status_property
      const write = async (version: number, value: string | null) => {
        const row = await unwrap(
          api.PATCH('/api/v1/database-rows/{row_id}', {
            params: { path: { row_id: item.id } },
            body: { base_version: version, values: { [prop]: value } },
          }),
        )
        await client.invalidateQueries({ queryKey: databaseKeys.all })
        return row
      }
      mutation.mutate(async () => {
        const row = await write(item.row.version, item.row.complete_status)
        return () => write(row.version, item.row.previous_status)
      })
    }
  }
  return {
    act,
    busy: mutation.isPending,
    filing,
    closeFile: () => setFiling(null),
    undo: undo
      ? () => {
          if (!mutation.isPending)
            mutation.mutate(async () => {
              await undo()
            })
        }
      : undefined,
  }
}
