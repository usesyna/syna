import { RotateCw, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { iconXs } from '@/components/ui/icon'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/cn'
import { voiceName } from '../voiceName'
import type { PendingFile } from './useAttachments'

/** The files of the message being written: previews, progress, a way to remove or retry. */
export function PendingFiles({
  files,
  onRemove,
  onRetry,
  disabled,
}: {
  files: PendingFile[]
  onRemove: (localId: string) => void
  onRetry: (localId: string) => void
  disabled?: boolean
}) {
  const { t, i18n } = useTranslation('conversations')
  return (
    <ul aria-label={t('composer.files')} className="flex flex-wrap gap-2 px-2.5 pt-2.5">
      {files.map((file) => (
        <li
          key={file.localId}
          className={cn(
            'group/file relative flex h-14 max-w-60 items-center gap-2.5 overflow-hidden rounded-md border bg-glass-hover pr-8',
            file.state === 'failed' ? 'border-danger' : 'border-glass-divider',
            file.preview ? 'pl-0' : 'pl-3',
          )}
        >
          {file.preview ? (
            <img src={file.preview} alt="" className="h-full w-14 shrink-0 object-cover" />
          ) : (
            <FileKindIcon kind={kindOfName(file.name)} className="shrink-0 text-fg-subtle" />
          )}
          <span className="min-w-0 text-xs leading-snug">
            <span className="block truncate font-medium text-fg">
              {voiceName(file.name, file.type) ?? file.name}
            </span>
            <span
              className={cn(
                'block truncate',
                file.state === 'failed' ? 'text-danger-text' : 'text-fg-subtle',
              )}
            >
              {file.state === 'failed'
                ? errorMessage(file.error)
                : file.state === 'uploading'
                  ? t('composer.uploading', { percent: Math.round(file.progress * 100) })
                  : formatBytes(file.size, i18n.language)}
            </span>
          </span>
          {file.state === 'uploading' ? (
            <span
              aria-hidden
              className="absolute inset-x-0 bottom-0 h-0.5 bg-secondary transition-[width] duration-(--duration-base)"
              style={{ width: `${Math.max(4, file.progress * 100)}%` }}
            />
          ) : null}
          <span className="absolute top-1 right-1 flex flex-col gap-0.5">
            <button
              type="button"
              disabled={disabled}
              aria-label={t('composer.removeFile', { name: file.name })}
              onClick={() => onRemove(file.localId)}
              className="grid size-5 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
            >
              <X aria-hidden className={iconXs} />
            </button>
            {file.state === 'failed' ? (
              <button
                type="button"
                disabled={disabled}
                aria-label={t('composer.retryFile', { name: file.name })}
                onClick={() => onRetry(file.localId)}
                className="grid size-5 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
              >
                <RotateCw aria-hidden className={iconXs} />
              </button>
            ) : null}
          </span>
        </li>
      ))}
    </ul>
  )
}
