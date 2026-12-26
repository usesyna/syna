import { useQuery, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button, IconButton } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import type { Message } from '../api'
import { MessageBody } from './MessageBody'

const KEPT_MS = 30 * 60_000

/** Whether the model of the workspace may work on the texts of this conversation. */
export function useLanguageTools(conversationId: string, enabled = true): boolean {
  const guest = isGuest(useCurrentWorkspace())
  return Boolean(
    useQuery({
      queryKey: ['language-tools', conversationId],
      enabled: enabled && !guest,
      staleTime: 5 * 60_000,
      retry: false,
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/conversations/{conversation_id}/language', {
            params: { path: { conversation_id: conversationId } },
          }),
        ),
    }).data?.available,
  )
}

/** Whether the translation shows. Kept outside the row, which leaves the page as people scroll. */
export function useTranslationShown(messageId: string): [boolean, (shown: boolean) => void] {
  const queryClient = useQueryClient()
  const queryKey = ['translation-shown', messageId]
  const shown = useQuery({
    queryKey,
    queryFn: () => false,
    initialData: false,
    staleTime: Infinity,
    gcTime: KEPT_MS,
  }).data
  return [shown, (next) => queryClient.setQueryData(queryKey, next)]
}

/** The message in the language of the reader, under it and for them alone. */
export function Translation({
  message,
  me,
  onClose,
}: {
  message: Message
  me: string
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const language = i18n.resolvedLanguage === 'it' ? 'it' : 'en'
  const found = useQuery({
    queryKey: ['translation', message.id, message.body, language],
    staleTime: Infinity,
    gcTime: KEPT_MS,
    retry: false,
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/messages/{message_id}/translation', {
          params: { path: { message_id: message.id } },
          body: { language },
        }),
      ),
  })
  const state = found.data?.state
  const problem = found.isError
    ? errorMessage(found.error)
    : state && state !== 'ready'
      ? t(`translation.state.${state}`)
      : null
  return (
    <section
      aria-label={t('translation.title')}
      aria-busy={found.isFetching}
      className="mt-1.5 max-w-[80ch] border-l-2 border-border-strong pl-3"
    >
      <header className="flex min-h-6 items-center gap-2 text-xs text-fg-subtle">
        <span className="font-semibold text-fg-muted">{t('translation.title')}</span>
        {t('commands.onlyYou')}
        <IconButton
          size="xs"
          label={t('translation.hide')}
          icon={<X aria-hidden />}
          onClick={onClose}
        />
      </header>
      {found.isFetching ? (
        <div className="grid gap-2 py-1">
          <span role="status" className="sr-only">
            {t('translation.working')}
          </span>
          <Skeleton className="w-3/4" />
        </div>
      ) : problem ? (
        <p role="status" className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          {problem}
          {found.isError || state === 'failed' ? (
            <Button size="xs" onClick={() => void found.refetch()}>
              {t('catchUp.again')}
            </Button>
          ) : null}
        </p>
      ) : (
        <MessageBody body={found.data?.text ?? ''} me={me} className="min-w-0" />
      )}
    </section>
  )
}
