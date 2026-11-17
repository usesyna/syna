import { CircleCheck, Download, Info, RotateCcw, TriangleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import { useMemoryFile, useRetryExtraction } from './api'
import { canRetry, describeExtraction, isPending } from './extraction'
import { FileKindIcon } from './FileKindIcon'
import type { FileKind } from './limits'
import { attachmentUrl } from '@/features/pages/page/upload'

const toneText = {
  neutral: 'text-fg-muted',
  success: 'text-success-text',
  warning: 'text-warning-text',
  danger: 'text-danger-text',
} as const

/** Whether a memory item is an uploaded file, which has a file card above its text. */
export function isFileItem(item: { source_type: string; item_type: string }): boolean {
  return item.source_type === 'upload' && item.item_type === 'file'
}

/**
 * The file behind an uploaded item: its name, type and size, a way to download
 * the original, and how reading its text went, with what to do when it failed.
 * The text itself is the item's content, shown below.
 */
export function FileBlock({ itemId, canManage }: { itemId: string; canManage: boolean }) {
  const { t, i18n } = useTranslation('files')
  const query = useMemoryFile(itemId)
  const retry = useRetryExtraction()

  if (query.isPending) {
    return (
      <div aria-busy className="grid gap-2 rounded-md border border-border p-3">
        <span className="sr-only">{t('detail.reading')}</span>
        <Skeleton className="h-3.5 w-2/3" />
        <Skeleton className="w-1/3" />
      </div>
    )
  }
  if (query.isError) {
    return (
      <div role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger-text">
        <p>{t('detail.loadFailed')}</p>
        <Button size="xs" className="mt-2" onClick={() => void query.refetch()}>
          {t('detail.retryLoad')}
        </Button>
      </div>
    )
  }

  const file = query.data
  const note = describeExtraction(file, t)
  const name = file.file_name ?? ''
  const Mark =
    note.tone === 'success' ? CircleCheck : note.tone === 'neutral' ? Info : TriangleAlert
  const pending = isPending(file.extraction.state)
  const facts = [
    t(`kind.${file.file_type as FileKind}`),
    file.size_bytes !== null ? formatBytes(file.size_bytes, i18n.language) : null,
    file.extraction.page_count ? t('detail.pages', { count: file.extraction.page_count }) : null,
  ].filter(Boolean)

  return (
    <section
      aria-label={t('detail.file')}
      className="grid gap-3 rounded-md border border-border p-3"
    >
      <div className="flex items-center gap-3">
        <span className="grid size-9 shrink-0 place-items-center rounded-sm bg-subtle">
          <FileKindIcon kind={file.file_type as FileKind} className="size-4.5 text-fg-muted" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium" title={name}>
            {name}
          </p>
          <p className="text-xs text-fg-subtle">{facts.join(' · ')}</p>
        </div>
        {file.attachment_id ? (
          <Button asChild size="sm">
            <a
              href={attachmentUrl(file.attachment_id)}
              download={name || undefined}
              aria-label={t('detail.downloadName', { name })}
            >
              <Download aria-hidden />
              {t('detail.download')}
            </a>
          </Button>
        ) : null}
      </div>
      {file.attachment_id ? null : <p className="text-xs text-fg-subtle">{t('detail.original')}</p>}

      <div className="grid gap-1 border-t border-border pt-3 text-sm">
        <div className="flex items-center gap-2">
          <Mark aria-hidden className={cn(iconSm, toneText[note.tone])} />
          <p role="status" className={cn('font-medium', toneText[note.tone])}>
            {note.label}
          </p>
          {canManage && canRetry(file.extraction.state) ? (
            <Button
              size="xs"
              className="ml-auto"
              loading={retry.isPending}
              onClick={() => retry.mutate(itemId)}
            >
              <RotateCcw aria-hidden className={iconSm} />
              {t('detail.retry')}
            </Button>
          ) : null}
        </div>
        {pending ? <Skeleton className="h-1 w-1/2" /> : null}
        {note.help ? <p className="text-fg-muted">{note.help}</p> : null}
        {retry.isError ? (
          <p role="alert" className="text-danger-text">
            {t('detail.retryFailed')}. {errorMessage(retry.error)}
          </p>
        ) : null}
      </div>
    </section>
  )
}
