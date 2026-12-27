import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  forgetWaiting,
  retryWaiting,
  sendWaiting,
  useWaiting,
  writtenOf,
} from '@/features/app/waiting'
import { refreshInboxes } from '@/features/capture/api'
import type { Message } from '@/features/conversations/api'
import { applyMessage } from '@/features/conversations/events'
import { useUploadLimit } from '@/features/files/useUploadLimit'
import type { WaitingItem } from '@/lib/server'
import { Line } from '../../lines/Line'
import { Help } from '../../lines/controls'
import { Ask } from '../pieces'

/** What was shared to Syna and is still on this phone. */
export function WaitingLine() {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const maxBytes = useUploadLimit()
  const { items, refused, sending } = useWaiting()
  const [letting, setLetting] = useState<WaitingItem | null>(null)
  const arrived = useCallback(
    (message: Message) => applyMessage(queryClient, message),
    [queryClient],
  )
  const send = useMutation({
    mutationFn: () => retryWaiting(maxBytes, arrived),
    onSuccess: () => refreshInboxes(queryClient),
  })
  const drop = useMutation({ mutationFn: forgetWaiting, onSettled: () => setLetting(null) })
  useEffect(() => void sendWaiting(maxBytes, arrived).catch(() => {}), [maxBytes, arrived])
  const name = (item: WaitingItem) =>
    item.title ||
    item.url ||
    item.text ||
    item.files[0]?.name ||
    item.note ||
    (writtenOf(item)?.kind === 'page' ? t('youPhone.waiting.pageName') : '')
  if (!items?.length) return <Line id="you.waiting" value={t('youPhone.waiting.none')} fixed />
  return (
    <>
      <Line id="you.waiting" value={t('youPhone.waiting.count', { count: items.length })}>
        <div className="grid gap-3">
          <Help>{t('youPhone.waiting.help')}</Help>
          <ul className="divide-y divide-border border-y border-border">
            {items.map((item) => (
              <li key={item.id} className="flex items-center gap-3 py-2">
                <span className="min-w-0 flex-1 text-sm">
                  <span className="block truncate font-medium">{name(item)}</span>
                  <span className="block text-fg-muted">
                    {refused[item.id] ??
                      t(
                        writtenOf(item)?.kind === 'page'
                          ? 'youPhone.waiting.page'
                          : sending === item.id
                            ? 'youPhone.waiting.sending'
                            : 'youPhone.waiting.next',
                      )}
                  </span>
                </span>
                <Button size="sm" disabled={sending === item.id} onClick={() => setLetting(item)}>
                  {t('youPhone.waiting.delete')}
                </Button>
              </li>
            ))}
          </ul>
          <Button
            className="justify-self-start"
            loading={send.isPending}
            onClick={() => send.mutate()}
          >
            {t('youPhone.waiting.send')}
          </Button>
        </div>
      </Line>
      <Ask
        open={letting !== null}
        onOpenChange={(open) => !open && setLetting(null)}
        title={t('youPhone.waiting.deleteTitle')}
        confirmLabel={t('youPhone.waiting.delete')}
        destructive
        pending={drop.isPending || (letting !== null && sending === letting.id)}
        onConfirm={() => letting && drop.mutate(letting.id)}
      >
        {t('youPhone.waiting.deleteBody')}
      </Ask>
    </>
  )
}
