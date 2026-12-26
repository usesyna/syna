import { FileArchive, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { ChangeEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { useFileDrag } from '@/features/files/FileDrop'
import { dropZoneFocus } from '@/features/files/modality'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'

export type Upload =
  | { phase: 'idle' }
  | { phase: 'sending'; file: File; fraction: number }
  | { phase: 'reading'; file: File }

interface ArchiveDropProps {
  upload: Upload
  problem: string | null
  maxMb: number
  onFiles: (files: File[]) => void
  onCancel: () => void
}

/** Where a zip is dropped or picked, then how much of it has gone out. */
export function ArchiveDrop({ upload, problem, maxMb, onFiles, onCancel }: ArchiveDropProps) {
  const { t, i18n } = useTranslation('imports')
  const inputRef = useRef<HTMLInputElement>(null)
  const busy = upload.phase !== 'idle'
  const dragging = useFileDrag({ enabled: !busy, onDrop: ({ files }) => onFiles(files) })

  // Closing the tab would lose the archive on its way.
  useEffect(() => {
    if (!busy) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy])

  function onPick(event: ChangeEvent<HTMLInputElement>) {
    onFiles(Array.from(event.target.files ?? []))
    event.target.value = ''
  }

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept=".zip,application/zip"
        tabIndex={-1}
        aria-hidden
        className="hidden"
        onChange={onPick}
      />
      {problem ? <FormAlert>{problem}</FormAlert> : null}
      {upload.phase === 'idle' ? (
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          aria-describedby="drop-hint"
          className={cn(
            'grid w-full cursor-pointer justify-items-center gap-1 rounded-lg border-[1.5px] border-dashed px-6 py-10 text-center outline-none',
            'transition-[background-color,border-color,box-shadow] duration-(--duration-fast) ease-out motion-reduce:transition-none',
            dropZoneFocus,
            dragging
              ? 'border-secondary bg-secondary-soft'
              : 'border-border-control bg-subtle hover:border-secondary hover:bg-subtle',
          )}
        >
          <span className="mb-1 grid size-10 place-items-center rounded-full bg-surface text-secondary-text shadow-control">
            <FileArchive aria-hidden />
          </span>
          <span className="font-display text-lg leading-snug font-semibold tracking-heading text-fg">
            {dragging ? t('source.dropNow') : t('source.drop')}
          </span>
          <span id="drop-hint" className="max-w-95 text-sm text-fg-muted">
            {t('source.dropHint', { mb: maxMb })}
          </span>
        </button>
      ) : (
        <div className="grid gap-3 rounded-lg border border-border bg-subtle p-4" aria-busy>
          <div className="flex items-center gap-3">
            <FileArchive aria-hidden className="shrink-0 text-fg-subtle" />
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium">{upload.file.name}</p>
              <p className="text-xs text-fg-subtle">
                {formatBytes(upload.file.size, i18n.language)}
              </p>
            </div>
            {upload.phase === 'sending' ? (
              <Button size="sm" onClick={onCancel}>
                <X aria-hidden />
                {t('source.cancel')}
              </Button>
            ) : null}
          </div>
          {upload.phase === 'sending' ? (
            <div className="grid gap-1.5">
              <div
                role="progressbar"
                aria-label={t('source.uploading', { name: upload.file.name })}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(upload.fraction * 100)}
                className="h-1.5 overflow-hidden rounded-full bg-muted"
              >
                <div
                  className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-fast) ease-out motion-reduce:transition-none"
                  style={{ width: `${upload.fraction * 100}%` }}
                />
              </div>
              <p role="status" className="text-sm text-fg-muted">
                {t('source.uploading', { name: upload.file.name })}
                <span aria-hidden className="tabular-nums">
                  {' '}
                  · {Math.round(upload.fraction * 100)}%
                </span>
              </p>
            </div>
          ) : (
            <div className="grid gap-2">
              <p role="status" className="text-sm font-medium">
                {t('source.reading')}
              </p>
              <p className="text-sm text-fg-muted">{t('source.readingHelp')}</p>
              <Skeleton className="w-2/3" />
              <Skeleton className="w-1/2" />
            </div>
          )}
        </div>
      )}
    </>
  )
}
