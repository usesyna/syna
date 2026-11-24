import { Globe, History, Lock } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { PageIcon } from '@/features/pages/PageIcon'
import type { SitePreview } from './api'

export function useSiteError() {
  const { t } = useTranslation('sites')
  return (error: unknown) => {
    const code = isApiError(error) ? error.code?.split('.')[1] : null
    switch (code) {
      case 'disabled':
      case 'address_taken':
      case 'preview_stale':
      case 'empty':
      case 'too_large':
      case 'not_found':
        return t(`errors.${code}`)
      default:
        return errorMessage(error)
    }
  }
}

export function PublishSiteDialog({
  preview,
  live,
  pending,
  error,
  onClose,
  onConfirm,
}: {
  preview: SitePreview
  live: boolean
  pending: boolean
  error: unknown
  onClose: () => void
  onConfirm: () => void
}) {
  const { t } = useTranslation('sites')
  const { t: common } = useTranslation()
  const describeError = useSiteError()
  const [accepted, setAccepted] = useState(false)
  const stale = isApiError(error, 409) && error.code === 'site.preview_stale'

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-140 flex-col">
        <DialogHeader title={t('previewTitle')} />
        <DialogBody className="min-h-0 overflow-auto">
          <DialogDescription>{t('previewDescription')}</DialogDescription>
          <p className="flex items-center gap-2 break-all font-medium text-fg">
            <Globe aria-hidden className="size-4 shrink-0" />
            {preview.url}
          </p>
          <ul className="divide-y divide-border rounded-md border border-border px-3 text-sm text-fg">
            {preview.nodes
              .filter((node) => node.included)
              .map((node) => (
                <li key={node.id} className="flex items-center gap-2 py-2">
                  <PageIcon kind={node.kind} icon={node.icon} className="size-4" />
                  <span className="min-w-0 flex-1 wrap-anywhere">
                    {node.title || t('untitled')}
                  </span>
                  {node.kind === 'html' && !node.confirmed && (
                    <span className="text-xs text-fg-subtle">{t('unpublishedChanges')}</span>
                  )}
                </li>
              ))}
          </ul>
          {preview.databases.length > 0 && (
            <details className="rounded-md border border-border p-3 text-sm">
              <summary className="cursor-pointer font-medium text-fg">{t('publicColumns')}</summary>
              <ul className="mt-2 space-y-3">
                {preview.databases.map((database) => (
                  <li key={database.id}>
                    <p className="font-medium text-fg">{database.title || t('untitled')}</p>
                    {database.views.map((view, index) => (
                      <p key={view.id ?? index}>
                        {view.name ?? t('databaseView', { number: index + 1 })} ·{' '}
                        {view.columns.map((column) => column.name).join(', ')}
                      </p>
                    ))}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {preview.attachments > 0 && <p>{t('attachmentCount', { count: preview.attachments })}</p>}
          <p className="flex items-start gap-2 text-sm">
            <Lock aria-hidden className="mt-0.5 size-4 shrink-0" />
            {t('previewPrivate')}
          </p>
          <label className="flex items-start gap-2 border-t border-border pt-3 text-sm text-fg">
            <input
              type="checkbox"
              className="mt-0.5 size-4 shrink-0 accent-accent"
              checked={accepted}
              onChange={(event) => setAccepted(event.currentTarget.checked)}
            />
            {t('confirm')}
          </label>
          {error ? <FormAlert>{describeError(error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter className="items-center">
          <span className="mr-auto inline-flex items-center gap-2 text-xs text-fg-subtle">
            <History aria-hidden className="size-4" />
            {t('audit')}
          </span>
          <DialogClose asChild>
            <Button>{common('ui.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            loading={pending}
            disabled={!accepted || stale}
            onClick={onConfirm}
          >
            {live ? t('republish') : t('publish')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
