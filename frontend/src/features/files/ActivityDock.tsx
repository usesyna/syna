import { useQueries, useQueryClient } from '@tanstack/react-query'
import {
  ChevronDown,
  ChevronUp,
  CircleCheck,
  Info,
  RotateCcw,
  TriangleAlert,
  X,
} from 'lucide-react'
import { useId, useLayoutEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { ApiError } from '@/api/client'
import { useLevels } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Button, IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useShell } from '@/features/shell/ShellContext'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import { paths } from '@/lib/paths'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { fileQuery, useRetryExtraction } from './api'
import { canRetry, describeExtraction, isPending } from './extraction'
import type { MemoryFile } from './extraction'
import { FileKindIcon } from './FileKindIcon'
import type { FileKind } from './limits'
import { ImportActivityRows, useImportActivity } from '@/features/imports/ImportActivity'
import { isActive } from './uploads'
import type { UploadEntry } from './uploads'
import { useUploadManager, useUploads } from './UploadsProvider'

const toneText = {
  neutral: 'text-fg-muted',
  success: 'text-success-text',
  warning: 'text-warning-text',
  danger: 'text-danger-text',
} as const

/** The reason an upload did not go through, in the person's language. */
function uploadError(error: unknown, t: ReturnType<typeof useTranslation<'files'>>['t']): string {
  if (error instanceof ApiError && error.code === 'attachment.too_large') {
    return t('upload.tooLarge', { mb: Number(error.params.limit_mb) || '' })
  }
  return errorMessage(error)
}

/**
 * Everything on its way into the workspace, at the bottom of the page: files
 * being uploaded and read, kept above the routes so that going elsewhere
 * changes nothing. It can be folded to one line.
 */
export function ActivityDock() {
  const { t } = useTranslation('files')
  const { t: tImports } = useTranslation('imports')
  const queryClient = useQueryClient()
  const imports = useImportActivity()
  const manager = useUploadManager()
  const entries = useUploads()
  const [folded, setFolded] = useState(false)
  const [seen, setSeen] = useState(0)
  const [dock, setDock] = useState<HTMLElement | null>(null)
  const panelId = useId()
  useRoomBelow(dock, useShell().scrollElement)

  // New files unfold the dock: the person just asked for them.
  if (entries.length > seen) setFolded(false)
  if (entries.length !== seen) setSeen(entries.length)

  const stored = entries.filter((entry) => entry.itemId)
  const reads = useQueries({
    queries: stored.map((entry) => fileQuery(queryClient, entry.itemId!)),
  })
  const fileOf = new Map<string, MemoryFile | undefined>(
    stored.map((entry, index) => [entry.id, reads[index]?.data]),
  )

  if (entries.length === 0 && imports.items.length === 0) return null

  const moving = entries.filter(isActive)
  const reading = entries.filter((entry) => isPending(fileOf.get(entry.id)?.extraction.state))
  const needAttention = entries.filter((entry) => {
    if (entry.phase === 'failed' || entry.phase === 'cancelled') return true
    const state = fileOf.get(entry.id)?.extraction.state
    return state === 'failed' || state === 'too_large' || state === 'no_text'
  })
  const settledCount = entries.length - moving.length
  const fraction = entries.length
    ? entries.reduce((sum, entry) => sum + (isActive(entry) ? entry.progress : 1), 0) /
      entries.length
    : 1

  const parts: string[] = []
  if (moving.length) {
    parts.push(t('dock.uploading', { done: settledCount, total: entries.length }))
  } else if (reading.length) {
    parts.push(t('dock.reading', { count: reading.length }))
  } else if (needAttention.length) {
    parts.push(t('dock.attention', { count: needAttention.length }))
  } else if (entries.length) {
    parts.push(t('dock.done', { count: entries.length }))
  }
  if (imports.running) parts.push(tImports('dock.running', { count: imports.running }))
  else if (imports.failed) parts.push(tImports('dock.failed', { count: imports.failed }))
  else if (imports.finished) parts.push(tImports('dock.finished', { count: imports.finished }))
  const summary = parts.join(' · ')
  const busy = moving.length > 0 || reading.length > 0 || imports.running > 0
  const shown = moving.length ? fraction : imports.running ? imports.fraction : null
  const groups: UploadEntry[][] = []
  for (const entry of entries) {
    const group = groups.find((items) => items[0]!.batchId === entry.batchId)
    if (group) group.push(entry)
    else groups.push([entry])
  }

  // Portalled to the body like every floating layer, so nothing in the shell clips it.
  return createPortal(
    <section
      ref={setDock}
      aria-label={t('dock.label')}
      className={cn(
        'glass fixed right-2 bottom-[calc(var(--space-2)+var(--bottom-inset))] left-2 z-(--z-float) overflow-hidden rounded-lg text-fg',
        'min-[761px]:right-auto min-[761px]:bottom-[calc(var(--shell-gap)+var(--space-3))] min-[761px]:left-[calc(var(--sidebar-width)+2*var(--shell-gap)+var(--space-3))] min-[761px]:w-96',
        'origin-bottom-left anim-pop',
        // Under a modal layer the dock steps aside: the veil covers it anyway, and
        // the screen keeps to its budget of blurred layers.
        '[body:has(.veil[data-state=open])_&]:invisible',
      )}
    >
      <div className="flex items-center gap-1 p-1">
        <button
          type="button"
          aria-expanded={!folded}
          aria-controls={panelId}
          onClick={() => setFolded(!folded)}
          className={cn(
            'press flex min-h-10 min-w-0 flex-1 cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-left',
            'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover',
            'focus-visible:shadow-focus focus-visible:outline-none',
          )}
        >
          <span className="min-w-0 flex-1">
            <span role="status" className="block truncate text-sm font-semibold">
              {summary}
            </span>
            {shown !== null ? (
              <span aria-hidden className="block text-xs text-fg-subtle tabular-nums">
                {Math.round(shown * 100)}%
              </span>
            ) : null}
          </span>
          {folded ? (
            <ChevronUp aria-hidden className="text-fg-subtle" />
          ) : (
            <ChevronDown aria-hidden className="text-fg-subtle" />
          )}
          <span className="sr-only">{folded ? t('dock.unfold') : t('dock.fold')}</span>
        </button>
        {busy ? null : (
          <IconButton
            label={t('dock.clear')}
            icon={<X aria-hidden />}
            onClick={() => manager.clearFinished()}
          />
        )}
      </div>
      {shown !== null ? (
        <div
          role="progressbar"
          aria-label={t('dock.progress')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(shown * 100)}
          className="mx-3 mb-1.5 h-0.5 overflow-hidden rounded-full bg-glass-active"
        >
          <div
            className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out motion-reduce:transition-none"
            style={{ width: `${shown * 100}%` }}
          />
        </div>
      ) : null}
      {folded ? null : (
        <div
          id={panelId}
          className="grid max-h-[min(20rem,45dvh)] gap-2 overflow-y-auto border-t border-glass-divider p-1 pb-1.5"
        >
          {groups.map((group) => (
            <UploadGroup key={group[0]!.batchId} entries={group} fileOf={fileOf} />
          ))}
          <ImportActivityRows items={imports.items} />
        </div>
      )}
    </section>,
    document.body,
  )
}

/**
 * Keeps the last rows of the page clear of the dock: the page that scrolls
 * under it ends with as much room as the dock takes, for as long as it shows.
 */
function useRoomBelow(dock: HTMLElement | null, main: HTMLElement | null) {
  useLayoutEffect(() => {
    if (!dock || !main) return
    const update = () => {
      main.style.setProperty('padding-bottom', `calc(${dock.offsetHeight}px + 2 * var(--space-4))`)
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(dock)
    return () => {
      observer.disconnect()
      main.style.removeProperty('padding-bottom')
    }
  }, [dock, main])
}

function UploadGroup({
  entries,
  fileOf,
}: {
  entries: UploadEntry[]
  fileOf: Map<string, MemoryFile | undefined>
}) {
  const { t } = useTranslation('files')
  const target = entries[0]!.target
  const levels = useLevels(target.workspaceId).data
  const level =
    target.levelRank === null ? undefined : levels?.find((item) => item.rank === target.levelRank)
  return (
    <div>
      <p className="flex items-center gap-2 px-2 pt-1.5 pb-1 text-xs text-fg-subtle">
        <span className="min-w-0 flex-1 truncate font-semibold">
          {t('dock.into', { project: target.projectName })}
        </span>
        {level ? <LevelTag level={level} /> : null}
      </p>
      <ul className="grid gap-px">
        {entries.map((entry) => (
          <UploadRow key={entry.id} entry={entry} file={fileOf.get(entry.id)} />
        ))}
      </ul>
    </div>
  )
}

function UploadRow({ entry, file }: { entry: UploadEntry; file: MemoryFile | undefined }) {
  const { t, i18n } = useTranslation('files')
  const manager = useUploadManager()
  const retry = useRetryExtraction()
  const narrow = useMediaQuery(NARROW_SCREEN)
  const percent = Math.round(entry.progress * 100)

  let status: ReactNode
  let tone: keyof typeof toneText = 'neutral'
  let help: string | null = null
  let icon: ReactNode = null
  let actions: ReactNode = null
  // A way to fix what went wrong, under the explanation: room for its label even on a phone.
  let fix: ReactNode = null

  const dismiss = (
    <IconButton
      label={t('row.dismiss', { name: entry.file.name })}
      tooltip={false}
      size="xs"
      icon={<X aria-hidden className={iconSm} />}
      onClick={() => manager.dismiss(entry.id)}
    />
  )

  switch (entry.phase) {
    case 'waiting':
      status = t('row.waiting')
      actions = (
        <IconButton
          label={t('row.cancel', { name: entry.file.name })}
          tooltip={false}
          size="xs"
          icon={<X aria-hidden className={iconSm} />}
          onClick={() => manager.cancel(entry.id)}
        />
      )
      break
    case 'sending':
      status = t('row.sending', { percent })
      actions = (
        <IconButton
          label={t('row.cancel', { name: entry.file.name })}
          tooltip={false}
          size="xs"
          icon={<X aria-hidden className={iconSm} />}
          onClick={() => manager.cancel(entry.id)}
        />
      )
      break
    case 'saving':
      status = t('row.saving')
      break
    case 'failed':
      status = t('row.failed')
      tone = 'danger'
      help = uploadError(entry.error, t)
      icon = <TriangleAlert aria-hidden className={cn(iconSm, 'text-danger-text')} />
      fix = (
        <Button size="xs" onClick={() => manager.retry(entry.id)}>
          <RotateCcw aria-hidden className={iconSm} />
          {t('row.retryUpload')}
        </Button>
      )
      actions = dismiss
      break
    case 'cancelled':
      status = t('row.cancelled')
      fix = (
        <Button size="xs" onClick={() => manager.retry(entry.id)}>
          <RotateCcw aria-hidden className={iconSm} />
          {t('row.retryUpload')}
        </Button>
      )
      actions = dismiss
      break
    case 'stored': {
      const open = entry.itemId
        ? narrow
          ? paths.memory(entry.target.workspaceSlug, entry.itemId)
          : `${paths.memories(entry.target.workspaceSlug)}?item=${entry.itemId}`
        : null
      if (!file) {
        status = t('row.stored')
      } else {
        const note = describeExtraction(file, t)
        status = note.label
        tone = note.tone
        help = note.help
        if (note.tone === 'success') {
          icon = <CircleCheck aria-hidden className={cn(iconSm, 'text-success-text')} />
        } else if (note.tone === 'warning' || note.tone === 'danger') {
          icon = <TriangleAlert aria-hidden className={cn(iconSm, toneText[note.tone])} />
        } else if (!isPending(file.extraction.state)) {
          icon = <Info aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
        }
      }
      const settled = file && !isPending(file.extraction.state)
      fix =
        file && canRetry(file.extraction.state) ? (
          <Button size="xs" loading={retry.isPending} onClick={() => retry.mutate(file.item.id)}>
            <RotateCcw aria-hidden className={iconSm} />
            {t('row.retryReading')}
          </Button>
        ) : null
      actions = (
        <>
          {open ? (
            <Button asChild size="xs" variant="ghost">
              <Link to={open}>{t('row.open')}</Link>
            </Button>
          ) : null}
          {settled ? dismiss : null}
        </>
      )
      break
    }
  }

  const reading = entry.phase === 'stored' && isPending(file?.extraction.state)

  return (
    <li className="flex gap-2.5 rounded-md px-2 py-1.5 transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover">
      <FileKindIcon
        kind={(file?.file_type as FileKind | undefined) ?? entry.kind}
        className="mt-0.5 shrink-0 text-fg-subtle"
      />
      <div className="grid min-w-0 flex-1 gap-1">
        <div>
          <p className="truncate text-sm font-medium" title={entry.file.name}>
            {entry.file.name}
          </p>
          <p className={cn('flex items-center gap-1.5 text-xs', toneText[tone])}>
            {icon}
            <span className="min-w-0 truncate">{status}</span>
            <span className="shrink-0 text-fg-subtle">
              · {formatBytes(entry.file.size, i18n.language)}
            </span>
          </p>
        </div>
        {entry.phase === 'sending' || entry.phase === 'saving' ? (
          <div
            role="progressbar"
            aria-label={entry.file.name}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={entry.phase === 'saving' ? undefined : percent}
            className="h-1 overflow-hidden rounded-full bg-glass-active"
          >
            <div
              className={cn(
                'h-full rounded-full bg-secondary transition-[width] duration-(--duration-fast) ease-out motion-reduce:transition-none',
                entry.phase === 'saving' && 'motion-safe:animate-pulse',
              )}
              style={{ width: `${percent}%` }}
            />
          </div>
        ) : null}
        {reading ? <Skeleton className="h-1 w-1/2" /> : null}
        {help ? <p className="text-xs leading-snug text-fg-muted">{help}</p> : null}
        {fix ? <div className="flex flex-wrap gap-1 pt-0.5">{fix}</div> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-start gap-1">{actions}</div> : null}
    </li>
  )
}
