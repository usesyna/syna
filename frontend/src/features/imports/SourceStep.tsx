import { FileArchive, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { isAbort } from '@/api/upload'
import type { Project } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { useFileDrag } from '@/features/files/FileDrop'
import { dropZoneFocus } from '@/features/files/modality'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import { useCreateImport } from './api'
import type { ImportFormat } from './api'
import { importPaths } from './paths'
import { importErrorMessage } from './codes'

/** The server's default; a larger archive is refused there, with the same sentence. */
const MAX_ARCHIVE_MB = 500

const FORMATS: ImportFormat[] = ['notion', 'obsidian']

type Upload =
  | { phase: 'idle' }
  | { phase: 'sending'; file: File; fraction: number }
  | { phase: 'reading'; file: File }

interface SourceStepProps {
  workspaceSlug: string
  project: Project
  initialSource: ImportFormat
  /** A page of the project to import into, from the pages menu. */
  parentPageId: string | null
}

/** Step one: say where the notes come from, how to export them, and drop the zip. */
export function SourceStep({
  workspaceSlug,
  project,
  initialSource,
  parentPageId,
}: SourceStepProps) {
  const { t, i18n } = useTranslation('imports')
  const navigate = useNavigate()
  const create = useCreateImport()
  const inputRef = useRef<HTMLInputElement>(null)
  const controller = useRef<AbortController | null>(null)
  const [source, setSource] = useState<ImportFormat>(initialSource)
  const [upload, setUpload] = useState<Upload>({ phase: 'idle' })
  const [problem, setProblem] = useState<string | null>(null)

  const busy = upload.phase !== 'idle'
  const dragging = useFileDrag({ enabled: !busy, onDrop: ({ files }) => start(files) })

  // Closing the tab would lose the archive on its way.
  useEffect(() => {
    if (!busy) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy])

  function start(files: File[]) {
    if (busy) return
    const file = files[0]
    if (!file) return
    setProblem(null)
    if (!/\.zip$/i.test(file.name)) {
      setProblem(t('source.notZip', { name: file.name, source: t(`source.${source}.name`) }))
      return
    }
    if (file.size > MAX_ARCHIVE_MB * 1024 * 1024) {
      setProblem(t('source.tooLarge', { name: file.name, mb: MAX_ARCHIVE_MB }))
      return
    }
    const abort = new AbortController()
    controller.current = abort
    setUpload({ phase: 'sending', file, fraction: 0 })
    create.mutate(
      {
        projectId: project.id,
        file,
        format: source,
        parentPageId,
        signal: abort.signal,
        onProgress: (fraction) =>
          setUpload((current) =>
            current.phase === 'idle'
              ? current
              : fraction >= 1
                ? { phase: 'reading', file }
                : { phase: 'sending', file, fraction },
          ),
      },
      {
        onSuccess: (created) =>
          void navigate(importPaths.run(workspaceSlug, project.slug, created.id), {
            replace: true,
          }),
        onError: (error) => {
          setUpload({ phase: 'idle' })
          if (!isAbort(error)) setProblem(importErrorMessage(error))
        },
      },
    )
    if (files.length > 1) setProblem(t('source.several', { name: file.name }))
  }

  function onPick(event: ChangeEvent<HTMLInputElement>) {
    start(Array.from(event.target.files ?? []))
    event.target.value = ''
  }

  return (
    <div className="grid gap-8">
      <ChoiceList
        legend={t('source.legend')}
        value={source}
        onValueChange={(next) => {
          setSource(next)
          setProblem(null)
        }}
        choices={FORMATS.map((format) => ({
          value: format,
          label: t(`source.${format}.name`),
          description: t(`source.${format}.about`),
        }))}
      />

      <section aria-labelledby="how-to-export" className="grid gap-2">
        <h2 id="how-to-export" className="text-sm font-semibold">
          {t('source.howTitle', { source: t(`source.${source}.name`) })}
        </h2>
        <ol className="grid gap-2 text-sm text-fg-muted">
          {([1, 2, 3] as const).map((index) => (
            <li key={index} className="flex gap-3">
              <span
                aria-hidden
                className="mt-px grid size-5 shrink-0 place-items-center rounded-full bg-muted text-2xs font-bold text-fg-muted tabular-nums"
              >
                {index}
              </span>
              <span className="min-w-0 pt-px">{t(`source.${source}.step${index}`)}</span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="drop-zip" className="grid gap-2">
        <h2 id="drop-zip" className="text-sm font-semibold">
          {t('source.dropTitle')}
        </h2>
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
              {t('source.dropHint', { mb: MAX_ARCHIVE_MB })}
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
                <Button size="sm" onClick={() => controller.current?.abort()}>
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
      </section>
    </div>
  )
}
