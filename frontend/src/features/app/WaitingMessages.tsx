import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Clock } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { applyMessage } from '@/features/conversations/events'
import { useUploadLimit } from '@/features/files/useUploadLimit'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { forgetWaiting, retryWaiting, useWaiting, writtenOf } from './waiting'

/** The messages written here that did not leave yet, above where one writes. */
export function WaitingMessages({
  conversations,
  threadRootId = null,
  className,
}: {
  /** The conversation, and the one it is reached by across workspaces. */
  conversations: (string | undefined)[]
  threadRootId?: string | null
  className?: string
}) {
  const { t } = useTranslation('app')
  const toast = useToast()
  const queryClient = useQueryClient()
  const maxBytes = useUploadLimit()
  const { items, refused, sending } = useWaiting()
  const retry = useMutation({
    mutationFn: () => retryWaiting(maxBytes, (message) => applyMessage(queryClient, message)),
  })
  const drop = useMutation({
    mutationFn: forgetWaiting,
    onError: () => toast({ title: t('unsent.notDeleted'), tone: 'error' }),
  })
  const here = items?.filter((item) => {
    const written = writtenOf(item)
    return (
      written?.kind === 'message' &&
      conversations.includes(written.conversation) &&
      written.thread_root_id === threadRootId
    )
  })
  if (!here?.length) return null
  return (
    <ul aria-label={t('unsent.label')} className={cn('grid gap-1.5', className)}>
      {here.map((item) => (
        <li
          key={item.id}
          className="rounded-md border border-dashed border-border-control bg-surface px-3 py-2 text-sm shadow-pop"
        >
          <p className="line-clamp-4 break-words whitespace-pre-line">
            {item.text || t('unsent.files')}
          </p>
          <p
            role="status"
            className={cn(
              'mt-1 flex items-center gap-1.5 text-xs',
              refused[item.id] ? 'text-danger-text' : 'text-fg-muted',
            )}
          >
            <Clock aria-hidden className="size-3 shrink-0" />
            {refused[item.id]
              ? t('unsent.refused', { reason: refused[item.id] })
              : t(sending === item.id ? 'unsent.sending' : 'unsent.waiting')}
          </p>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {refused[item.id] ? (
              <Button size="sm" loading={retry.isPending} onClick={() => retry.mutate()}>
                {t('unsent.retry')}
              </Button>
            ) : null}
            <CopyText text={item.text ?? ''} />
            <Button
              size="sm"
              disabled={sending === item.id || drop.isPending}
              onClick={() => drop.mutate(item.id)}
            >
              {t('unsent.delete')}
            </Button>
          </div>
        </li>
      ))}
    </ul>
  )
}

export function CopyText({ text }: { text: string }) {
  const { t } = useTranslation('app')
  const toast = useToast()
  if (!text) return null
  return (
    <Button
      size="sm"
      onClick={() =>
        void navigator.clipboard.writeText(text).then(
          () => toast({ title: t('unsent.copied') }),
          () => toast({ title: t('unsent.notCopied'), tone: 'error' }),
        )
      }
    >
      {t('unsent.copy')}
    </Button>
  )
}
