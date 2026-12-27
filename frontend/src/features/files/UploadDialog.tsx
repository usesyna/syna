import { FolderX, Plus, Upload, X } from 'lucide-react'
import { useRef, useState } from 'react'
import type { ChangeEvent, DragEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { LevelSelect } from '@/components/LevelSelect'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { iconSm } from '@/components/ui/icon'
import { useWritableProjects } from '@/features/memories/api'
import { ItemLevel } from '@/features/memories/marks'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import type { Dropped } from './FileDrop'
import { FileKindIcon } from './FileKindIcon'
import { dropZoneFocus, lastInputWasKeyboard } from './modality'
import { checkFiles, kindOfName, MAX_FILE_MB, MAX_FILES } from './limits'
import type { Refusal } from './limits'
import { useUploadManager } from './UploadsProvider'

/** Files that arrived from outside the dialog, such as a drop on the page. */
export interface Arrival extends Dropped {
  /** Changes with every arrival, so that the same files can come twice. */
  id: number
}

interface UploadDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Files to add as they come, from drops on the page behind the dialog. */
  arrival?: Arrival | null
  /** Slug of the project to start in, such as the one the list is filtered on. */
  projectSlug?: string
  /** The only project the files can go to, such as the one whose Files tab is open. */
  projectId?: string
}

/** Choose files, where they go and who can read them: nothing leaves before the person says so. */
export function UploadDialog({
  open,
  onOpenChange,
  arrival,
  projectSlug,
  projectId,
}: UploadDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-150 flex-col">
        {open ? (
          <UploadForm
            arrival={arrival}
            projectSlug={projectSlug}
            fixedProjectId={projectId}
            onDone={() => onOpenChange(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function startProject(projects: Project[], slug: string | undefined): Project | undefined {
  return (
    projects.find((project) => project.slug === slug) ??
    projects.find((project) => project.is_default) ??
    projects[0]
  )
}

interface Notice {
  file: string
  reason: Refusal
}

function UploadForm({
  arrival,
  projectSlug,
  fixedProjectId,
  onDone,
}: {
  arrival?: Arrival | null
  projectSlug?: string
  fixedProjectId?: string
  onDone: () => void
}) {
  const { t, i18n } = useTranslation('files')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const manager = useUploadManager()
  const projects = useWritableProjects(workspace)
  const levels = useLevels(workspace.id).data ?? []
  const inputRef = useRef<HTMLInputElement>(null)

  const [files, setFiles] = useState<File[]>([])
  const [notices, setNotices] = useState<Notice[]>([])
  const [folders, setFolders] = useState(0)
  const [projectId, setProjectId] = useState<string | undefined>(undefined)
  const [levelRank, setLevelRank] = useState<number | undefined>(undefined)
  const [over, setOver] = useState(false)
  const [seen, setSeen] = useState<number | null>(null)
  // The drop zone takes focus as the dialog opens: its ring shows only for the keyboard.
  const [ring, setRing] = useState(lastInputWasKeyboard)

  function add(incoming: File[], droppedFolders = 0) {
    const checked = checkFiles(files, incoming)
    setFiles([...files, ...checked.accepted])
    setNotices(checked.refused.map(({ file, reason }) => ({ file: file.name, reason })))
    setFolders(droppedFolders)
  }

  // Files dropped on the page while the dialog is open join the others.
  if (arrival && arrival.id !== seen) {
    setSeen(arrival.id)
    add(arrival.files, arrival.folders)
  }

  // A fixed project is that one or none: files never fall back to another project's readers.
  const project = fixedProjectId
    ? projects.find((item) => item.id === fixedProjectId)
    : (projects.find((item) => item.id === projectId) ?? startProject(projects, projectSlug))
  // The project's own level is the safe start: nothing is wider than the project decided.
  const chosenLevel = levelRank ?? project?.default_level_rank
  const level = levels.find((item) => item.rank === chosenLevel)
  const totalBytes = files.reduce((sum, file) => sum + file.size, 0)

  function onPick(event: ChangeEvent<HTMLInputElement>) {
    add(Array.from(event.target.files ?? []))
    // The same file can be picked again after it was removed.
    event.target.value = ''
  }

  function onDragOver(event: DragEvent) {
    if (Array.from(event.dataTransfer.types).includes('Files')) setOver(true)
  }

  function submit() {
    if (!project || files.length === 0) return
    if (fixedProjectId && project.id !== fixedProjectId) return
    manager.add(
      {
        workspaceId: workspace.id,
        workspaceSlug: workspace.slug,
        projectId: project.id,
        projectName: project.name,
        levelRank: isPersonal ? null : (chosenLevel ?? null),
      },
      files,
    )
    onDone()
  }

  const reasonText = (notice: Notice) =>
    t(`dialog.refused.${notice.reason}`, {
      name: notice.file,
      mb: MAX_FILE_MB,
      count: MAX_FILES,
    })

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
      onKeyDown={() => setRing(true)}
      className="flex min-h-0 flex-col"
    >
      <DialogHeader title={t('dialog.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <DialogDescription className="sr-only">{t('dialog.lead')}</DialogDescription>
        <input
          ref={inputRef}
          type="file"
          multiple
          tabIndex={-1}
          aria-hidden
          className="hidden"
          onChange={onPick}
        />

        {files.length === 0 ? (
          <button
            type="button"
            autoFocus
            onClick={() => inputRef.current?.click()}
            onDragEnter={onDragOver}
            onDragOver={onDragOver}
            onDragLeave={() => setOver(false)}
            onDrop={() => setOver(false)}
            className={cn(
              'grid w-full cursor-pointer justify-items-center gap-1 rounded-lg border-[1.5px] border-dashed px-6 py-9 text-center outline-none',
              'transition-[background-color,border-color,box-shadow] duration-(--duration-fast) ease-out motion-reduce:transition-none',
              ring && dropZoneFocus,
              over
                ? 'border-secondary bg-glass-accent'
                : 'border-border-control bg-glass-control hover:border-secondary hover:bg-glass-hover',
            )}
          >
            <span className="mb-1 grid size-10 place-items-center rounded-full bg-surface text-secondary-text shadow-control">
              <Upload aria-hidden />
            </span>
            <span className="font-display text-lg leading-snug font-semibold tracking-heading text-fg">
              {t('dialog.drop')}
            </span>
            <span className="text-sm text-fg-muted">{t('dialog.dropHint')}</span>
            <span className="mt-1 max-w-95 text-xs text-fg-subtle">
              {t('dialog.limits', { count: MAX_FILES, mb: MAX_FILE_MB })}
            </span>
          </button>
        ) : (
          <div className="grid gap-2">
            <ul
              aria-label={t('dialog.chosen')}
              className="-mx-2 grid max-h-56 gap-px overflow-y-auto"
            >
              {files.map((file) => (
                <li
                  key={`${file.name}-${file.size}-${file.lastModified}`}
                  className="flex items-center gap-2.5 rounded-md py-1.5 pr-1 pl-2 transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover"
                >
                  <FileKindIcon kind={kindOfName(file.name)} className="shrink-0 text-fg-subtle" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-fg">{file.name}</span>
                    <span className="block text-xs text-fg-subtle">
                      {t(`kind.${kindOfName(file.name)}`)} · {formatBytes(file.size, i18n.language)}
                    </span>
                  </span>
                  <IconButton
                    label={t('dialog.remove', { name: file.name })}
                    tooltip={false}
                    size="xs"
                    icon={<X aria-hidden className={iconSm} />}
                    onClick={() => setFiles(files.filter((other) => other !== file))}
                  />
                </li>
              ))}
            </ul>
            <div className="flex items-center justify-between gap-2 border-t border-glass-divider pt-2 text-xs text-fg-subtle">
              <span>
                {t('dialog.summary', { count: files.length })} ·{' '}
                {formatBytes(totalBytes, i18n.language)}
              </span>
              <Button
                size="xs"
                variant="ghost"
                onClick={() => inputRef.current?.click()}
                disabled={files.length >= MAX_FILES}
              >
                <Plus aria-hidden className={iconSm} />
                {t('dialog.addMore')}
              </Button>
            </div>
          </div>
        )}

        {notices.length || folders ? (
          <ul
            role="status"
            className="grid gap-1 rounded-md bg-warning-soft px-3 py-2 text-sm text-warning-text"
          >
            {notices.map((notice, index) => (
              <li key={`${notice.file}-${index}`}>{reasonText(notice)}</li>
            ))}
            {folders ? (
              <li className="flex items-start gap-1.5">
                <FolderX aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
                {t('dialog.folders', { count: folders })}
              </li>
            ) : null}
          </ul>
        ) : null}

        <div className={cn('grid gap-4', isPersonal ? '' : 'sm:grid-cols-2')}>
          <FormField label={t('dialog.project')}>
            <Select
              value={project?.id ?? ''}
              disabled={Boolean(fixedProjectId)}
              onChange={(event) => {
                setProjectId(event.target.value)
                setLevelRank(undefined)
              }}
            >
              {(fixedProjectId ? (project ? [project] : []) : projects).map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </Select>
          </FormField>
          {isPersonal ? null : (
            <LevelSelect
              levels={levels}
              value={chosenLevel}
              onChange={setLevelRank}
              clearance={workspace.clearance_rank}
              projectDefault={project?.default_level_rank}
              defaultHint={t('dialog.projectDefault')}
            />
          )}
        </div>

        {project ? (
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-glass-control px-3 py-2 text-sm text-fg-muted">
            {isPersonal ? (
              t('dialog.whoPersonal')
            ) : (
              <>
                {chosenLevel !== undefined ? <ItemLevel rank={chosenLevel} /> : null}
                <span>
                  {t('dialog.who', {
                    project: project.name,
                    level: level ? levelName(level, tCommon) : '',
                  })}
                </span>
              </>
            )}
          </p>
        ) : null}
      </DialogBody>
      <DialogFooter className="items-center">
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button autoFocus type="submit" variant="primary" disabled={files.length === 0 || !project}>
          <Upload aria-hidden />
          {t('dialog.submit', { count: files.length })}
        </Button>
      </DialogFooter>
    </form>
  )
}
