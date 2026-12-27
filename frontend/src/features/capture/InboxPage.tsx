import {
  ExternalLink,
  FolderInput,
  Mail,
  Paperclip,
  Pencil,
  Plus,
  RotateCw,
  Trash2,
} from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { errorMessage } from '@/api/errors'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button, IconButton } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { EmptyState } from '@/components/ui/EmptyState'
import { Spinner } from '@/components/ui/Spinner'
import { iconSm } from '@/components/ui/icon'
import { TopBarSlot, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatBytes, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import {
  captureFileUrl,
  isReading,
  restoreDraft,
  useCaptureInbox,
  useCreateCapture,
  useDiscardCapture,
  useRetryFetch,
} from './api'
import type { Capture } from './api'
import { captureName, hostOf } from './draft'
import { VoicePlayer } from '@/features/conversations/message/VoicePlayer'
import { voiceName } from '@/features/conversations/voiceName'
import { EditDialog } from './EditDialog'
import { openQuickCapture } from './events'
import { FileDialog } from './FileDialog'
import { capturePaths } from './paths'

/** The inbox: what you kept while doing something else, waiting to be filed. Only yours. */
export function InboxPage() {
  const { t } = useTranslation('capture')
  const inbox = useCaptureInbox()
  const [params, setParams] = useSearchParams()
  const [editing, setEditing] = useState<Capture | null>(null)
  usePageTitle(t('title'))

  // The filing dialog follows the address, so that "File it now" in the toast of a new capture
  // arrives here with it open.
  const wanted = params.get('file')
  const filing = (wanted && inbox.data?.find((item) => item.id === wanted)) || null

  return (
    <Page title={t('title')} lead={t('lead')}>
      <TopBarSlot slot="actions">
        <Button size="sm" onClick={openQuickCapture}>
          <Plus aria-hidden />
          {t('new')}
        </Button>
      </TopBarSlot>
      {inbox.isPending ? (
        <ListLoading rows={4} />
      ) : inbox.isError ? (
        <LoadError
          error={inbox.error}
          onRetry={() => void inbox.refetch()}
          className="p-0 sm:p-0"
        />
      ) : inbox.data.length === 0 ? (
        <EmptyState
          titleAs="h2"
          title={t('empty.title')}
          description={t('empty.body')}
          actions={
            <>
              <Button variant="primary" onClick={openQuickCapture}>
                <Plus aria-hidden />
                {t('new')}
              </Button>
              <Button asChild>
                <Link to={capturePaths.settings}>{t('empty.bookmarklet')}</Link>
              </Button>
            </>
          }
        />
      ) : (
        <ul aria-label={t('title')} className="-mt-2 border-t border-border">
          {inbox.data.map((capture) => (
            <CaptureRow
              key={capture.id}
              capture={capture}
              onEdit={() => setEditing(capture)}
              onFile={() => setParams({ file: capture.id })}
            />
          ))}
        </ul>
      )}
      <EditDialog capture={editing} onClose={() => setEditing(null)} />
      <FileDialog capture={filing} onClose={() => setParams({}, { replace: true })} />
    </Page>
  )
}

function CaptureRow({
  capture,
  onEdit,
  onFile,
}: {
  capture: Capture
  onEdit: () => void
  onFile: () => void
}) {
  const { t, i18n } = useTranslation('capture')
  const notify = useToast()
  const discard = useDiscardCapture()
  const restore = useCreateCapture()
  const retry = useRetryFetch()
  const host = hostOf(capture.url)
  const name = captureName(capture)
  const failed = capture.fetch.state === 'failed'

  async function remove() {
    try {
      // Refreshing the inbox removes this row before the mutation finishes.
      await discard.mutateAsync(capture)
    } catch (error) {
      notify({ tone: 'error', title: t('deleteFailed'), description: errorMessage(error) })
      return
    }
    // Its files go with it: nothing could bring them back.
    if (capture.files.length) {
      notify({ title: t('deletedWithFiles', { count: capture.files.length }) })
      return
    }
    notify({
      title: t('deleted'),
      action: {
        label: t('undo'),
        onClick: () => {
          void restore
            .mutateAsync(restoreDraft(capture))
            .catch((error: unknown) =>
              notify({ tone: 'error', title: t('undoFailed'), description: errorMessage(error) }),
            )
        },
      },
    })
  }

  return (
    <li className="grid gap-1.5 border-b border-border py-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:gap-x-6">
      <div className="min-w-0">
        <p className="text-md leading-snug font-semibold text-fg">
          {capture.url ? (
            <a
              href={capture.url}
              target="_blank"
              rel="noreferrer noopener"
              className="rounded-xs underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
            >
              {name}
            </a>
          ) : (
            name
          )}
        </p>
        <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
          {host ? (
            <>
              <span className="inline-flex items-center gap-1">
                <ExternalLink aria-hidden className="size-3" />
                {host}
              </span>
              <DotSeparator />
            </>
          ) : null}
          <span>{formatRelative(capture.created_at, i18n.language)}</span>
          {capture.client === 'bookmarklet' || capture.client === 'share' ? (
            <>
              <DotSeparator />
              <span>{t(`via.${capture.client}`)}</span>
            </>
          ) : null}
          {capture.sender ? (
            <>
              <DotSeparator />
              <span className="inline-flex min-w-0 items-center gap-1">
                <Mail aria-hidden className="size-3 shrink-0" />
                <span className="truncate">{t('via.email', { sender: capture.sender })}</span>
              </span>
            </>
          ) : null}
        </p>
        {isReading(capture) ? (
          <p role="status" className="mt-2 flex items-center gap-2 text-sm text-fg-muted">
            <Spinner />
            {t('reading')}
          </p>
        ) : failed ? (
          <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-warning-text">
            <span title={capture.fetch.error ?? undefined}>{t('readFailed')}</span>
            <Button
              size="xs"
              variant="ghost"
              loading={retry.isPending}
              onClick={() => retry.mutate(capture.id)}
            >
              <RotateCw aria-hidden className={iconSm} />
              {t('retry')}
            </Button>
          </p>
        ) : capture.excerpt ? (
          <p className="mt-2 line-clamp-3 max-w-(--measure) text-sm leading-normal text-fg-muted">
            {capture.excerpt}
          </p>
        ) : null}
        {capture.files.length ? (
          <ul aria-label={t('files')} className="mt-2 flex flex-wrap gap-x-4 gap-y-2 text-sm">
            {capture.files.map((file) => (
              <li
                key={file.id}
                className={cn(
                  'inline-flex min-w-0 flex-wrap items-center gap-1.5',
                  file.content_type.startsWith('audio/') && 'w-full',
                )}
              >
                <FilePreview address={captureFileUrl(capture.id, file.id)} file={file} />
                {voiceName(file.name, file.content_type) ? null : (
                  <>
                    <Paperclip aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
                    <a
                      href={captureFileUrl(capture.id, file.id)}
                      className="truncate rounded-xs text-fg underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                    >
                      {file.name}
                    </a>
                    <span className="shrink-0 text-xs text-fg-subtle tabular-nums">
                      {formatBytes(file.size_bytes, i18n.language)}
                    </span>
                  </>
                )}
              </li>
            ))}
          </ul>
        ) : null}
        {capture.note && capture.note.trim() !== name ? (
          <p className="mt-2 max-w-(--measure) border-l-2 border-border-strong pl-2.5 text-sm whitespace-pre-line text-fg">
            {capture.note}
          </p>
        ) : null}
      </div>
      <div className="flex items-start gap-1 sm:pt-0.5">
        <Button size="sm" onClick={onFile}>
          <FolderInput aria-hidden />
          {t('file.action')}
        </Button>
        <IconButton label={t('edit.action')} icon={<Pencil aria-hidden />} onClick={onEdit} />
        <IconButton
          label={t('delete')}
          icon={<Trash2 aria-hidden />}
          disabled={discard.isPending}
          onClick={() => void remove()}
        />
      </div>
    </li>
  )
}

/** What a photo or a recording is, without opening it. */
function FilePreview({ address, file }: { address: string; file: Capture['files'][number] }) {
  const type = file.content_type
  if (/^image\/(png|jpeg|gif|webp)$/.test(type))
    return (
      <a href={address} tabIndex={-1} aria-hidden className="w-full">
        <img
          src={address}
          alt=""
          loading="lazy"
          className="h-24 max-w-full rounded-sm border border-border object-cover"
        />
      </a>
    )
  if (type.startsWith('audio/'))
    return (
      <div className="w-full max-w-90">
        <VoicePlayer url={address} type={type} size={file.size_bytes} />
      </div>
    )
  return null
}
