import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Copy, RotateCw, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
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
    <ul
      aria-label={t('unsent.label')}
      className={cn(
        // Many of them leave the messages in sight.
        'max-h-[25dvh] divide-y divide-border overflow-y-auto rounded-md border border-dashed border-border-control bg-surface shadow-pop',
        className,
      )}
    >
      {here.map((item) => (
        <li key={item.id} className="flex items-start gap-1 py-1.5 pr-1.5 pl-3 text-sm">
          <div className="min-w-0 flex-1 py-1">
            <p className="line-clamp-3 break-words whitespace-pre-line">
              {item.text || t('unsent.files')}
            </p>
            <p
              role="status"
              className={cn(
                'mt-0.5 text-xs',
                refused[item.id] ? 'text-danger-text' : 'text-fg-muted',
              )}
            >
              {refused[item.id]
                ? t('unsent.refused', { reason: refused[item.id] })
                : t(sending === item.id ? 'unsent.sending' : 'unsent.waiting')}
            </p>
          </div>
          {refused[item.id] ? (
            <IconButton
              label={t('unsent.retry')}
              icon={<RotateCw aria-hidden />}
              disabled={retry.isPending}
              onClick={() => retry.mutate()}
            />
          ) : null}
          {item.text ? <CopyText text={item.text} compact /> : null}
          <IconButton
            label={t('unsent.delete')}
            icon={<Trash2 aria-hidden />}
            disabled={sending === item.id || drop.isPending}
            onClick={() => drop.mutate(item.id)}
          />
        </li>
      ))}
    </ul>
  )
}

export function CopyText({ text, compact = false }: { text: string; compact?: boolean }) {
  const { t } = useTranslation('app')
  const toast = useToast()
  const copy = () =>
    void navigator.clipboard.writeText(text).then(
      () => toast({ title: t('unsent.copied') }),
      () => toast({ title: t('unsent.notCopied'), tone: 'error' }),
    )
  return compact ? (
    <IconButton label={t('unsent.copy')} icon={<Copy aria-hidden />} onClick={copy} />
  ) : (
    <Button size="sm" onClick={copy}>
      {t('unsent.copy')}
    </Button>
  )
}
