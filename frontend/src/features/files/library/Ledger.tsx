import { ChevronRight, Trash2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Project } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { trashesWithPage, useBatchFiles, useFileDetail } from './api'
import type { FileBatch, FileQuery, ProjectFile } from './api'
import { FileFacts, FileLevel, UsedIn, useFileMeta } from './details'
import { batchUsage, dayHeading, groupByDay, middleTruncate, sharedType } from './grouping'
import {
  ChoiceBox,
  formatTime,
  UploaderMark,
  useBytes,
  useIsMe,
  UsedCell,
  useUploaderName,
} from './marks'
import { groupState } from './selection'
import type { Selection } from './selection'
import { Thumbnail } from './Thumbnail'

/** Keys of what the keyboard can stand on: a batch (`b:`) or a file (`f:`). */
export const batchNav = (id: string) => `b:${id}`
export const fileNav = (id: string) => `f:${id}`

const focusBar =
  'before:absolute before:top-3 before:bottom-3 before:left-0 before:w-0.5 before:rounded-full before:bg-secondary'

export interface LedgerProps {
  project: Project
  batches: FileBatch[]
  query: FileQuery
  /** A lens or a filter is on: every batch shows its files. */
  forceOpen: boolean
  open: ReadonlySet<string>
  onToggle: (batchId: string) => void
  focus: string | null
  onFocus: (nav: string) => void
  peek: string | null
  onPeek: (fileId: string | null) => void
  /** The buttons of a file's peek, after the ones every reader has. */
  peekActions: (file: ProjectFile) => ReactNode
  /** The quiet buttons that show on a hovered or focused row. */
  rowActions: (file: ProjectFile) => ReactNode
  onQuickLook: (file: ProjectFile) => void
  selected: Selection
  onCheck: (file: ProjectFile, range: boolean) => void
  onCheckBatch: (batch: FileBatch, files: ProjectFile[]) => void
  /** Moves a duplicate upload to the trash, for the people who may. */
  onTrashBatch?: (batch: FileBatch) => void
  /** The batches of the last filters, still shown while the new ones load. */
  stale?: boolean
}

/**
 * The ledger: files grouped by upload batch, day by day. A batch says who
 * uploaded what and where it went; it opens on its files, and a file opens on
 * its peek, in place.
 */
export function Ledger(props: LedgerProps) {
  const { i18n, t } = useTranslation('files')
  const days = groupByDay(props.batches)
  let index = 0
  return (
    <div
      role="tree"
      tabIndex={0}
      data-files-list
      data-files-surface
      aria-label={t('library.ledger.label')}
      aria-activedescendant={props.focus ? `files-${props.focus}` : undefined}
      className="outline-none"
    >
      {days.map((day) => {
        const heading = dayHeading(day.date, i18n.language)
        return (
          <section key={day.key} aria-label={heading.date}>
            <h3 className="mt-5.5 mb-1 flex items-baseline gap-2.5 pl-29 font-display text-sm leading-snug font-semibold tracking-heading max-[820px]:pl-3">
              {heading.relative ? t(`library.ledger.${heading.relative}`) : heading.date}
              {heading.relative ? (
                <span className="font-text text-xs font-normal tracking-normal text-fg-subtle">
                  {heading.date}
                </span>
              ) : null}
            </h3>
            {day.batches.map((batch) => (
              <Batch key={batch.id} batch={batch} order={index++} {...props} />
            ))}
          </section>
        )
      })}
    </div>
  )
}

function Batch({ batch, order, ...props }: LedgerProps & { batch: FileBatch; order: number }) {
  const { t, i18n } = useTranslation('files')
  const bytes = useBytes()
  const name = useUploaderName()
  const isMe = useIsMe()
  const open = props.forceOpen || props.open.has(batch.id)
  const more = useBatchFiles(props.project.id, batch.id, props.query, open && batch.more)
  const files = (open && more.data) || batch.files
  const nav = batchNav(batch.id)
  const focused = props.focus === nav
  const chosen = groupState(
    props.selected,
    files.map((file) => file.id),
  )
  const usage = batchUsage(batch)
  const type = batch.more ? null : sharedType(batch.files)
  const what =
    batch.file_count === 1 && batch.files[0]
      ? t('library.ledger.one', { name: middleTruncate(batch.files[0].name, 44) })
      : type
        ? t(`library.ledger.kinds.${type}`, { count: batch.file_count })
        : t('library.ledger.kinds.mixed', { count: batch.file_count })
  const usageText =
    usage.kind === 'none'
      ? t('library.ledger.usage.none')
      : usage.kind === 'onePage'
        ? t('library.ledger.usage.onePage', {
            count: batch.file_count,
            title: usage.page.title || t('library.untitled'),
          })
        : usage.kind === 'allPages'
          ? t('library.ledger.usage.allPages')
          : t('library.ledger.usage.some', { used: usage.used, unused: usage.unused })
  const second = [
    batch.uploader.kind === 'agent' && batch.uploader.client_name && batch.uploader.owner_name
      ? t('library.agentOfShort', { owner: batch.uploader.owner_name })
      : null,
    bytes(batch.total_bytes),
    usageText,
  ]
    .filter(Boolean)
    .join(' · ')
  const film = batch.files.slice(0, batch.file_count > 6 ? 5 : 6)

  return (
    <div className="relative rounded-md [&+&]:mt-0.5">
      <div
        role="treeitem"
        aria-expanded={open}
        aria-level={1}
        aria-selected={chosen === 'all'}
        data-focused={focused || undefined}
        data-nav={nav}
        id={`files-${nav}`}
        onClick={() => {
          props.onFocus(nav)
          props.onToggle(batch.id)
        }}
        style={{ animationDelay: `${Math.min(order, 16) * 14}ms` }}
        className={cn(
          'group/row relative grid min-h-15 cursor-default grid-cols-[1.5rem_3.5rem_minmax(0,1fr)_auto_1.5rem] items-center gap-3 rounded-md py-2 pr-2.5 pl-3',
          'scroll-mt-[calc(var(--files-bar,53px)+1rem)] scroll-mb-24',
          'anim-fade transition-colors duration-(--duration-fast) hover:bg-subtle',
          focused && cn('bg-subtle', focusBar),
          'max-[820px]:grid-cols-[1.5rem_minmax(0,1fr)_1.5rem] max-[820px]:gap-2.5 max-[820px]:pl-2',
        )}
      >
        <span className="grid place-items-center">
          <ChoiceBox
            state={chosen}
            label={t('library.ledger.chooseBatch')}
            shown={props.selected.size > 0 || focused}
            onPick={() => props.onCheckBatch(batch, files)}
          />
        </span>
        <span className="text-right text-sm text-fg-muted tabular-nums max-[820px]:hidden">
          {formatTime(batch.started_at, i18n.language)}
        </span>
        <span className="flex min-w-0 items-center gap-2.5">
          <UploaderMark uploader={batch.uploader} size="md" />
          <span className="min-w-0">
            <span className="block truncate text-md max-[820px]:line-clamp-2 max-[820px]:whitespace-normal">
              {t(isMe(batch.uploader) ? 'library.ledger.uploadedYou' : 'library.ledger.uploaded', {
                who: name(batch.uploader),
                what,
              })
                .split('**')
                .map((part, i) =>
                  i % 2 ? (
                    <b key={i} className="font-semibold">
                      {part}
                    </b>
                  ) : (
                    part
                  ),
                )}
            </span>
            <span className="block truncate text-xs text-fg-subtle tabular-nums">
              <span className="min-[821px]:hidden">
                {formatTime(batch.started_at, i18n.language)} ·{' '}
              </span>
              {second}
            </span>
          </span>
        </span>
        <span aria-hidden className="flex gap-1 max-[820px]:hidden">
          {open
            ? null
            : film.map((file) => (
                <span
                  key={file.id}
                  className="block h-8.25 w-11 overflow-hidden rounded-xs bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)]"
                >
                  <Thumbnail file={file} size="film" />
                </span>
              ))}
          {!open && batch.file_count > 6 ? (
            <span className="grid h-8.25 w-8.25 place-items-center rounded-xs bg-muted text-2xs text-fg-muted tabular-nums">
              +{formatNumber(batch.file_count - 5, i18n.language)}
            </span>
          ) : null}
        </span>
        <ChevronRight
          aria-hidden
          className={cn(
            'size-4 text-fg-subtle transition-transform duration-(--duration-base) ease-out',
            open && 'rotate-90',
          )}
        />
      </div>
      {batch.duplicate_of ? (
        <DuplicateFlag batch={batch} onTrash={props.onTrashBatch} stale={props.stale} />
      ) : null}
      {open ? (
        <div
          role="group"
          className="anim-fade mb-2 ml-26 border-l border-border pl-2 max-[820px]:ml-3 max-[820px]:pl-1.5"
        >
          {files.map((file) => (
            <FileRow key={file.id} file={file} {...props} />
          ))}
          {more.isPending && batch.more ? (
            <div className="px-2.5 py-2">
              <Skeleton className="w-40" />
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

function DuplicateFlag({
  batch,
  onTrash,
  stale,
}: {
  batch: FileBatch
  onTrash?: (batch: FileBatch) => void
  stale?: boolean
}) {
  const { t, i18n } = useTranslation('files')
  const earlier = batch.duplicate_of
  if (!earlier) return null
  // Imported files go only with their page: the button counts what will move.
  const movable = batch.more
    ? batch.file_count
    : batch.files.filter((file) => !trashesWithPage(file)).length
  const sameDay =
    new Date(earlier.started_at).toDateString() === new Date(batch.started_at).toDateString()
  const when = sameDay
    ? t('library.ledger.atTime', { time: formatTime(earlier.started_at, i18n.language) })
    : t('library.ledger.onDay', {
        date: new Intl.DateTimeFormat(i18n.language, { day: 'numeric', month: 'short' }).format(
          new Date(earlier.started_at),
        ),
        time: formatTime(earlier.started_at, i18n.language),
      })
  return (
    <div className="mr-2.5 mb-1.5 ml-29 flex items-center gap-2.5 rounded-md bg-accent-soft py-2 pr-2.5 pl-3 text-sm max-[820px]:mx-0 max-[820px]:flex-wrap max-[820px]:items-start max-[820px]:py-2.5">
      <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-accent max-[820px]:mt-2" />
      <p className="min-w-0 flex-1 max-[820px]:basis-[calc(100%-1rem)]">
        <b className="font-semibold">{t('library.ledger.duplicateTitle')}</b>{' '}
        {earlier.page
          ? t('library.ledger.duplicateBodyPage', {
              count: batch.file_count,
              when,
              page: earlier.page.title || t('library.untitled'),
            })
          : t('library.ledger.duplicateBody', { count: batch.file_count, when })}
      </p>
      {onTrash && movable ? (
        <Button
          size="sm"
          disabled={stale}
          onClick={() => onTrash(batch)}
          className="text-danger-text hover:not-disabled:text-danger-text max-[820px]:ml-4"
        >
          <Trash2 aria-hidden />
          {t('library.ledger.trashCopies', { count: movable })}
        </Button>
      ) : null}
    </div>
  )
}

function FileRow({ file, ...props }: LedgerProps & { file: ProjectFile }) {
  const bytes = useBytes()
  const { t } = useTranslation('files')
  const nav = fileNav(file.id)
  const focused = props.focus === nav
  const peeking = props.peek === file.id
  const chosen = props.selected.has(file.id)
  return (
    <>
      <div
        role="treeitem"
        aria-level={2}
        aria-selected={chosen}
        data-focused={focused || undefined}
        aria-expanded={peeking}
        data-nav={nav}
        data-file={file.id}
        id={`files-${nav}`}
        onClick={(event) => {
          props.onFocus(nav)
          // ⌘ or Ctrl chooses the file, Shift the range up to it; a plain click opens it.
          if (event.metaKey || event.ctrlKey || event.shiftKey) {
            props.onCheck(file, event.shiftKey)
            return
          }
          props.onPeek(peeking ? null : file.id)
        }}
        className={cn(
          'group/row relative grid h-10 cursor-default grid-cols-[1.5rem_2.5rem_minmax(0,1fr)_4.5rem_11.875rem_auto] items-center gap-2.5 rounded-sm pr-2 pl-2.5 text-sm',
          'scroll-mt-[calc(var(--files-bar,53px)+1rem)] scroll-mb-24',
          'transition-colors duration-(--duration-fast) hover:bg-subtle',
          focused && cn('bg-subtle', focusBar),
          chosen && 'bg-secondary-soft hover:bg-secondary-soft',
          'max-[820px]:h-auto max-[820px]:grid-cols-[1.5rem_2.5rem_minmax(0,1fr)] max-[820px]:py-1.5',
        )}
      >
        <span className="grid place-items-center">
          <ChoiceBox
            state={chosen ? 'all' : 'none'}
            label={t('library.row.choose', { name: file.name })}
            shown={props.selected.size > 0 || focused}
            onPick={(range) => props.onCheck(file, range)}
          />
        </span>
        <span className="block h-7.5 w-10 overflow-hidden rounded-xs bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)]">
          <Thumbnail file={file} size="row" />
        </span>
        <span className="min-w-0">
          <span className="flex min-w-0 items-center gap-2">
            <span className="truncate font-medium" title={file.name}>
              {middleTruncate(file.name, 46)}
            </span>
            {file.level_rank !== props.project.default_level_rank ? (
              <FileLevel rank={file.level_rank} className="shrink-0" />
            ) : null}
          </span>
          <span className="hidden min-w-0 items-center gap-1.5 text-xs text-fg-subtle max-[820px]:flex">
            <span className="shrink-0 tabular-nums">{bytes(file.size_bytes)}</span>
            <span aria-hidden>·</span>
            <UsedCell file={file} className="min-w-0" />
          </span>
        </span>
        <span className="justify-self-end text-fg-muted tabular-nums max-[820px]:hidden">
          {bytes(file.size_bytes)}
        </span>
        <UsedCell file={file} className="max-[820px]:hidden" />
        <span className="flex gap-0.5 opacity-0 transition-opacity duration-(--duration-fast) group-hover/row:opacity-100 group-focus-within/row:opacity-100 group-data-focused/row:opacity-100 pointer-coarse:opacity-100 max-[820px]:hidden">
          {props.rowActions(file)}
        </span>
      </div>
      {peeking ? <Peek file={file} {...props} /> : null}
    </>
  )
}

function Peek({ file, project, peekActions, onQuickLook }: LedgerProps & { file: ProjectFile }) {
  const { t } = useTranslation('files')
  const meta = useFileMeta()
  const detail = useFileDetail(project.id, file.id, file.trashed_at ? 'trash' : 'live')
  const pageCount = file.extraction?.page_count
  return (
    <div
      role="region"
      aria-label={t('library.peek.label', { name: file.name })}
      onClick={(event) => event.stopPropagation()}
      className="anim-rise mt-1 mb-2.5 ml-8.5 grid grid-cols-[18.75rem_minmax(0,1fr)] gap-5 rounded-md bg-surface p-4 shadow-[inset_0_0_0_1px_var(--color-border)] max-[820px]:ml-0 max-[820px]:grid-cols-1"
    >
      <button
        type="button"
        aria-label={t('library.quickLook.open', { name: file.name })}
        onClick={() => onQuickLook(file)}
        className="relative aspect-4/3 cursor-zoom-in self-start overflow-hidden rounded-sm bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)] focus-visible:shadow-focus focus-visible:outline-none"
      >
        <Thumbnail file={file} size="panel" />
        {pageCount ? (
          <span className="absolute right-2 bottom-2 rounded-xs bg-inverse/72 px-1.75 py-0.5 text-2xs text-fg-inverse tabular-nums">
            1 / {pageCount}
          </span>
        ) : null}
      </button>
      <div className="min-w-0">
        <h3 className="font-display text-xl leading-tight font-semibold tracking-heading break-words">
          {file.name}
        </h3>
        <p className="mt-0.5 text-xs text-fg-subtle">{meta(file)}</p>
        <div className="mt-3 flex flex-wrap gap-1.5">{peekActions(file)}</div>
        <div className="mt-3.5 grid grid-cols-2 gap-4 max-[820px]:grid-cols-1">
          <UsedIn project={project} file={file} detail={detail.data} loading={detail.isPending} />
          <FileFacts project={project} file={file} />
        </div>
      </div>
    </div>
  )
}

/** Rows in the shape of the ledger while it loads. */
export function LedgerSkeleton() {
  return (
    <div aria-hidden className="pt-6">
      {Array.from({ length: 7 }, (_, index) => (
        <div
          key={index}
          className="grid h-15 grid-cols-[1.5rem_3.5rem_minmax(0,1fr)_13.75rem] items-center gap-3 pr-2.5 pl-3 max-[820px]:grid-cols-[minmax(0,1fr)]"
        >
          <span className="max-[820px]:hidden" />
          <Skeleton className="w-10 justify-self-end max-[820px]:hidden" />
          <span className="flex items-center gap-2.5">
            <Skeleton className="size-6.5 rounded-full" />
            <span className="grid flex-1 gap-1.5">
              <Skeleton style={{ width: `${45 + ((index * 13) % 30)}%` }} />
              <Skeleton className="h-2 w-1/3" />
            </span>
          </span>
          <span className="flex gap-1 max-[820px]:hidden">
            {Array.from({ length: 4 }, (_, film) => (
              <Skeleton key={film} className="h-8.25 w-11" />
            ))}
          </span>
        </div>
      ))}
    </div>
  )
}
