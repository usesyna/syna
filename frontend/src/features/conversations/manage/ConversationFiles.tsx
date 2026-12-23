import { Download, MessageSquareText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { formatBytes } from '@/lib/format'
import { paths } from '@/lib/paths'
import { attachmentUrl, useConversationFiles } from '../api'
import type { Conversation } from '../api'
import { isInlineImage } from '../message/Attachments'
import type { PeopleDirectory } from '../people'
import { fullMoment } from '../time'

/** Everything posted in the conversation, with the way back to its message. */
export function ConversationFiles({
  conversation,
  people,
  onClose,
}: {
  conversation: Conversation
  people: PeopleDirectory
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const navigate = useNavigate()
  const files = useConversationFiles(conversation.id)
  if (files.isPending) return <Skeleton className="h-40" />
  if (files.isError) return <LoadError error={files.error} onRetry={() => void files.refetch()} />
  const items = files.data.pages.flatMap((page) => page.items)
  if (!items.length) return <p className="text-sm text-fg-muted">{t('files.none')}</p>
  return (
    <div className="grid gap-3">
      <ul className="grid gap-1" aria-label={t('files.title')}>
        {items.map(({ file, message_id, thread_root_id, author_id, created_at }) => {
          const href = attachmentUrl(conversation.id, file.id)
          return (
            <li
              key={file.id}
              className="flex items-center gap-3 rounded-md py-1.5 pr-1 pl-2 hover:bg-subtle"
            >
              <span className="grid size-10 shrink-0 place-items-center overflow-hidden rounded-sm bg-muted text-fg-muted">
                {isInlineImage(file) ? (
                  <img src={href} alt="" loading="lazy" className="size-full object-cover" />
                ) : (
                  <FileKindIcon kind={kindOfName(file.file_name)} />
                )}
              </span>
              <span className="min-w-0 flex-1 leading-snug">
                <a
                  href={href}
                  target="_blank"
                  rel="noreferrer"
                  className="block truncate text-sm font-medium text-fg hover:underline"
                >
                  {file.file_name}
                </a>
                <span className="block truncate text-xs text-fg-subtle">
                  {[
                    author_id ? people.name(author_id) : null,
                    fullMoment(created_at, i18n.language),
                    formatBytes(file.size_bytes, i18n.language),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </span>
              <IconButton
                label={t('files.openMessage')}
                icon={<MessageSquareText aria-hidden />}
                onClick={() => {
                  onClose()
                  void navigate(
                    paths.messageThread(conversation.id, {
                      reply: thread_root_id ?? undefined,
                      message: message_id,
                    }),
                  )
                }}
              />
              <IconButton
                label={t('attachments.download', { name: file.file_name })}
                icon={<Download aria-hidden />}
                onClick={() => {
                  const link = document.createElement('a')
                  link.href = href
                  link.download = file.file_name
                  link.click()
                }}
              />
            </li>
          )
        })}
      </ul>
      {files.hasNextPage ? (
        <Button
          size="sm"
          variant="ghost"
          loading={files.isFetchingNextPage}
          onClick={() => void files.fetchNextPage()}
        >
          {t('files.more')}
        </Button>
      ) : null}
    </div>
  )
}
