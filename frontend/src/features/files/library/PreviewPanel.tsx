import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Project } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { useFileDetail } from './api'
import type { ProjectFile } from './api'
import { FileFacts, UsedIn, useFileMeta } from './details'

/** The preview of a file, its name and what it is: the head of the panel and of Quick Look. */
export function PreviewHead({
  file,
  preview,
  onPreview,
  className,
}: {
  file: ProjectFile
  preview: ReactNode
  /** Opens the preview large: Quick Look. */
  onPreview?: () => void
  className?: string
}) {
  const { t } = useTranslation('files')
  const meta = useFileMeta()
  const pages = file.extraction?.page_count
  return (
    <div className={className}>
      {preview ? (
        <button
          type="button"
          disabled={!onPreview}
          aria-label={t('library.quickLook.open', { name: file.name })}
          onClick={onPreview}
          className="relative block aspect-4/3 w-full overflow-hidden rounded-md bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)] enabled:cursor-zoom-in focus-visible:shadow-focus focus-visible:outline-none"
        >
          {preview}
          {pages ? (
            <span className="absolute right-2 bottom-2 rounded-xs bg-inverse/72 px-1.75 py-0.5 text-2xs text-fg-inverse tabular-nums">
              1 / {pages}
            </span>
          ) : null}
        </button>
      ) : null}
      <h2 className="mt-3.5 font-display text-xl leading-tight font-semibold tracking-heading break-words">
        {file.name}
      </h2>
      <p className="mt-0.5 text-xs text-fg-subtle">{meta(file)}</p>
    </div>
  )
}

/** "Identical copy of …": said in coral where a copy can be dealt with. */
export function CopyNote({ file, actions }: { file: ProjectFile; actions?: ReactNode }) {
  const { t } = useTranslation('files')
  if (!file.copy_of) return null
  return (
    <div className="mt-3.5 rounded-md bg-accent-soft px-3 py-2.5 text-sm leading-snug text-fg">
      <b className="font-semibold">{t('library.copy.title')}</b>{' '}
      {t('library.copy.body', { name: file.copy_of.name })}
      {actions ? <div className="mt-2 flex flex-wrap gap-1.5">{actions}</div> : null}
    </div>
  )
}

/** Where the file is used and its details, loaded with the pages that show it. */
export function FileSections({ project, file }: { project: Project; file: ProjectFile }) {
  const detail = useFileDetail(project.id, file.id, file.trashed_at ? 'trash' : 'live')
  return (
    <div className="mt-5 grid gap-5">
      <UsedIn project={project} file={file} detail={detail.data} loading={detail.isPending} />
      <FileFacts project={project} file={file} />
    </div>
  )
}

interface PreviewPanelProps {
  project: Project
  file: ProjectFile | undefined
  loading: boolean
  /** The buttons under the name. */
  actions: (file: ProjectFile) => ReactNode
  /** What can be done about a copy, in its note. */
  copyActions: (file: ProjectFile) => ReactNode
  /** At the foot of the panel: the trash. */
  footer?: (file: ProjectFile) => ReactNode
  /** Several files chosen: the panel speaks of them instead. */
  multiple?: ReactNode
  preview: (file: ProjectFile) => ReactNode
  onPreview: (file: ProjectFile) => void
}

/**
 * The panel beside the table: it follows the row the keyboard stands on, so
 * moving with ↑ ↓ changes the preview at once.
 */
export function PreviewPanel({
  project,
  file,
  loading,
  actions,
  copyActions,
  footer,
  multiple,
  preview,
  onPreview,
}: PreviewPanelProps) {
  const { t } = useTranslation('files')
  return (
    <aside
      aria-label={t('library.panel.label')}
      data-files-surface
      className={cn(
        'sticky top-[calc(var(--topbar-height)+var(--files-bar,53px))] h-[calc(var(--screen)-var(--topbar-height)-var(--files-bar,53px)-2*var(--shell-gap))]',
        'overflow-y-auto overscroll-contain border-l border-border bg-surface px-5 pt-5 pb-30',
        'max-[820px]:hidden',
      )}
    >
      {multiple ? (
        multiple
      ) : loading ? (
        <div aria-hidden className="grid gap-3">
          <Skeleton className="aspect-4/3 h-auto w-full rounded-md" />
          <Skeleton className="mt-2 h-4.5 w-3/4" />
          <Skeleton className="w-2/5" />
        </div>
      ) : file ? (
        <div key={file.id} className="anim-fade">
          <PreviewHead file={file} preview={preview(file)} onPreview={() => onPreview(file)} />
          <div className="mt-3.5 flex flex-wrap gap-1.5">{actions(file)}</div>
          <CopyNote file={file} actions={copyActions(file)} />
          <FileSections project={project} file={file} />
          {footer ? <div className="mt-5.5 border-t border-border pt-3">{footer(file)}</div> : null}
        </div>
      ) : (
        <p className="mt-2 text-xs text-fg-subtle">{t('library.panel.none')}</p>
      )}
    </aside>
  )
}

/** "Show the original": opens the file a copy repeats, at its own address. */
export function ShowOriginal({ onShow }: { onShow: () => void }) {
  const { t } = useTranslation('files')
  return (
    <Button size="xs" onClick={onShow}>
      {t('library.copy.showOriginal')}
    </Button>
  )
}
