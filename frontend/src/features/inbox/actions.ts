import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, ApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Capture } from '@/features/capture/api'
import { completeTask } from '@/features/tasks/write'
import { localDay } from '@/features/home/feed'
import { useSetRead } from '@/features/notifications/api'
import { memoryKeys } from '@/features/memories/api'
import { useToast } from '@/lib/toast'
import type { Entry } from './feed'

type Undo = () => void | Promise<unknown>
type Reason = NonNullable<Schemas['PublicationOutcome']['reason']>
type Review = { version: string; onSuccess: () => void }
export type Action = 'approve' | 'reject' | 'file' | 'done' | 'dismiss' | 'snooze'
export const keyFor = { approve: 'a', reject: 'x', file: 'f', done: 'd', dismiss: 'e', snooze: 's' }

/** An approved draft its rule could not publish. */
class NotPublished extends Error {
  constructor(readonly reason: Reason) {
    super(reason)
  }
}

const approvalErrors: Record<
  string,
  'approval.expired' | 'approval.decided' | 'approval.notEditor'
> = {
  'inbox.publication_expired': 'approval.expired',
  'inbox.publication_decided': 'approval.decided',
  'inbox.publication_not_editor': 'approval.notEditor',
}

export function actionsFor(item: Entry): Action[] {
  const result: Action[] = []
  if (item.kind === 'review') result.push('approve', 'reject')
  // A draft its approver no longer reads in full can only be rejected.
  if (item.kind === 'approval')
    result.push(...(item.publication.withheld ? [] : (['approve'] as const)), 'reject')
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
      notify({
        tone: 'error',
        title: t(error instanceof NotPublished ? 'approval.notPublished' : 'failed'),
        description:
          error instanceof NotPublished
            ? t(`approval.reasons.${error.reason}`)
            : error instanceof ApiError && error.code === 'memory.fact_changed'
              ? t('factChanged')
              : error instanceof ApiError && error.code && approvalErrors[error.code]
                ? t(approvalErrors[error.code]!)
                : errorMessage(error),
      }),
    onSettled: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ['inbox'] }),
        client.invalidateQueries({ queryKey: ['home'] }),
      ])
    },
  })
  function act(item: Entry, action: Action, review?: Review) {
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
    } else if ((action === 'approve' || action === 'reject') && item.kind === 'approval') {
      const path = { params: { path: { publication_id: item.id } } }
      mutation.mutate(async () => {
        if (action === 'reject') {
          await unwrap(api.POST('/api/v1/me/inbox/publications/{publication_id}/reject', path))
          return
        }
        const outcome = await unwrap(
          api.POST('/api/v1/me/inbox/publications/{publication_id}/approve', path),
        )
        if (outcome.reason) throw new NotPublished(outcome.reason)
        notify({ title: t('approval.published') })
      })
    } else if ((action === 'approve' || action === 'reject') && review) {
      mutation.mutate(
        async () => {
          try {
            await unwrap(
              api.POST('/api/v1/me/inbox/facts/{fact_id}/review', {
                params: { path: { fact_id: item.id } },
                body: { decision: action, expected_updated_at: review.version },
              }),
            )
          } finally {
            void client.invalidateQueries({ queryKey: memoryKeys.all })
          }
        },
        { onSuccess: review.onSuccess },
      )
    } else if (action === 'done' && item.kind === 'task' && item.row.status_property) {
      mutation.mutate(() => completeTask(client, item.row))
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
