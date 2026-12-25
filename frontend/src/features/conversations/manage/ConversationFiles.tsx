import { Download, MessageSquareText } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { formatBytes } from '@/lib/format'
import { paths } from '@/lib/paths'
import { attachmentUrl, useConversationFiles } from '../api'
import type { Attachment } from '../api'
import { isInlineImage, Lightbox } from '../message/Attachments'
import type { PeopleDirectory } from '../people'
import { formatMoment } from '../time'

/** Everything posted in the conversation, pictures first, with the way back to its message. */
export function ConversationFiles({
  anchor,
  sourceIds,
  split,
  people,
  onClose,
}: {
  /** The conversation the page is open at. */
  anchor: string
  /** Every conversation it shows: a direct one has one in each workspace in common. */
  sourceIds: string[]
  split?: boolean
  people: PeopleDirectory
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const navigate = useNavigate()
  const [picture, setPicture] = useState<{ file: Attachment; from: string } | null>(null)
  const files = useConversationFiles(sourceIds)
  if (files.isPending)
    return (
      <div aria-hidden className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-3">
        <Skeleton className="h-28" />
        <Skeleton className="h-28" />
        <Skeleton className="h-28" />
      </div>
    )
  if (files.isError) return <LoadError error={files.error} onRetry={() => void files.refetch()} />
  // A source with more to load may still hold files newer than another's: those wait for it.
  const pages = files.data.pages
  const reached = Object.keys(pages.at(-1)?.next ?? {}).map((id) =>
    Math.min(
      ...pages.flatMap((page) =>
        page.items
          .filter((item) => item.conversation_id === id)
          .map((item) => Date.parse(item.created_at)),
      ),
    ),
  )
  const items = pages
    .flatMap((page) => page.items)
    .filter((item) => reached.every((time) => Date.parse(item.created_at) >= time))
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
  if (!items.length)
    return <EmptyState titleAs="h2" title={t('files.none')} description={t('files.noneHelp')} />
  type Item = (typeof items)[number]
  const pictures = items.filter((item) => isInlineImage(item.file))
  const others = items.filter((item) => !isInlineImage(item.file))
  const from = (item: Item) => (item.author_id && people.name(item.author_id)) || ''
  const when = (item: Item) => formatMoment(item.created_at, i18n.language, t)
  const message = (item: Item) =>
    paths.messageThread(anchor, {
      split,
      reply: item.thread_root_id ?? undefined,
      message: item.message_id,
    })
  return (
    <div className="grid gap-7">
      {pictures.length ? (
        <section aria-labelledby="conversation-pictures">
          <h2 id="conversation-pictures" className="mb-2.5 text-sm font-semibold text-fg">
            {t('files.pictures')}
          </h2>
          <ul className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-x-3 gap-y-4">
            {pictures.map((item) => (
              <li key={item.file.id} className="min-w-0">
                <button
                  type="button"
                  aria-label={t('attachments.openImage', { name: item.file.file_name })}
                  onClick={() => setPicture({ file: item.file, from: item.conversation_id })}
                  className="block aspect-[4/3] w-full cursor-zoom-in overflow-hidden rounded-md border border-border bg-muted focus-visible:shadow-focus focus-visible:outline-none"
                >
                  <img
                    src={attachmentUrl(item.conversation_id, item.file.id)}
                    alt=""
                    loading="lazy"
                    className="size-full object-cover"
                  />
                </button>
                <Link
                  to={message(item)}
                  onClick={onClose}
                  aria-label={t('files.openMessageOf', { name: item.file.file_name })}
                  className="mt-1.5 flex items-baseline gap-2 text-xs text-fg-subtle hover:text-fg hover:underline"
                >
                  <span className="min-w-0 truncate font-medium text-fg-muted">{from(item)}</span>
                  <time dateTime={item.created_at} className="ml-auto shrink-0">
                    {when(item)}
                  </time>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {others.length ? (
        <section aria-labelledby="conversation-documents">
          <h2 id="conversation-documents" className="mb-1.5 text-sm font-semibold text-fg">
            {t('files.documents')}
          </h2>
          <ul className="grid divide-y divide-border">
            {others.map((item) => (
              <li key={item.file.id} className="flex items-center gap-3 py-2">
                <span className="grid size-9 shrink-0 place-items-center rounded-sm bg-muted text-fg-muted">
                  <FileKindIcon kind={kindOfName(item.file.file_name)} />
                </span>
                <span className="min-w-0 flex-1 leading-snug">
                  <a
                    href={attachmentUrl(item.conversation_id, item.file.id)}
                    target="_blank"
                    rel="noreferrer"
                    className="block truncate text-sm font-medium text-fg hover:underline"
                  >
                    {item.file.file_name}
                  </a>
                  <span className="flex gap-3 text-xs text-fg-subtle">
                    <span className="min-w-0 truncate">{from(item)}</span>
                    <time dateTime={item.created_at} className="shrink-0">
                      {when(item)}
                    </time>
                    <span className="shrink-0">
                      {formatBytes(item.file.size_bytes, i18n.language)}
                    </span>
                  </span>
                </span>
                <IconButton
                  label={t('files.openMessageOf', { name: item.file.file_name })}
                  icon={<MessageSquareText aria-hidden />}
                  onClick={() => {
                    onClose()
                    void navigate(message(item))
                  }}
                />
                <IconButton
                  label={t('attachments.download', { name: item.file.file_name })}
                  icon={<Download aria-hidden />}
                  onClick={() => {
                    const link = document.createElement('a')
                    link.href = attachmentUrl(item.conversation_id, item.file.id)
                    link.download = item.file.file_name
                    link.click()
                  }}
                />
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {files.hasNextPage ? (
        <Button
          size="sm"
          variant="ghost"
          className="justify-self-start"
          loading={files.isFetchingNextPage}
          onClick={() => void files.fetchNextPage()}
        >
          {t('files.more')}
        </Button>
      ) : null}
      <Lightbox
        conversationId={picture?.from ?? anchor}
        image={picture?.file ?? null}
        onClose={() => setPicture(null)}
      />
    </div>
  )
}
