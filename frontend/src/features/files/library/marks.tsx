import type { TFunction } from 'i18next'
import { Bot, FileText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Checkbox } from '@/components/ui/Checkbox'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import type { FileUploader, ProjectFile } from './api'
import { middleTruncate } from './grouping'

const isFromImport = (uploader: FileUploader) =>
  uploader.kind === 'person' && Boolean(uploader.name) && !uploader.user_id

/** Who uploaded, in a few letters: the person's avatar, or the mark of an agent. */
export function UploaderMark({
  uploader,
  size = 'sm',
  className,
}: {
  uploader: FileUploader
  size?: 'sm' | 'md'
  className?: string
}) {
  const { t } = useTranslation('files')
  if (uploader.kind === 'agent') {
    return (
      <span
        title={t('library.agent')}
        className={cn(
          'inline-grid shrink-0 place-items-center rounded-sm bg-muted text-fg-muted',
          size === 'md' ? 'size-6.5 rounded-[7px]' : 'size-5',
          className,
        )}
      >
        <Bot aria-hidden className={size === 'md' ? 'size-3.75' : 'size-3.25'} />
      </span>
    )
  }
  // A name of the product the file was brought in from, and no member.
  if (isFromImport(uploader)) {
    return (
      <span
        aria-hidden
        className={cn(
          'inline-block shrink-0 rounded-full bg-muted',
          size === 'md' ? 'size-6.5' : 'size-5',
          className,
        )}
      />
    )
  }
  return (
    <Avatar
      name={uploader.name ?? '?'}
      userId={uploader.user_id}
      size={size}
      decorative
      className={cn(size === 'md' && '[--avatar-size:26px]', className)}
    />
  )
}

/**
 * The choice box of a row: quiet until the row is hovered or focused, or once
 * anything is chosen. A click with Shift chooses the range from the last one.
 */
export function ChoiceBox({
  state,
  label,
  onPick,
  shown,
}: {
  state: 'all' | 'some' | 'none'
  label: string
  onPick: (range: boolean) => void
  /** Something is chosen, or the row has the keyboard: the box shows. */
  shown: boolean
}) {
  return (
    <Checkbox
      checked={state === 'all' ? true : state === 'some' ? 'indeterminate' : false}
      aria-label={label}
      onCheckedChange={() => {}}
      onClick={(event) => {
        event.stopPropagation()
        onPick(event.shiftKey)
      }}
      className={cn(
        'transition-opacity duration-(--duration-fast)',
        shown || state !== 'none'
          ? 'opacity-100'
          : 'opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100 max-[820px]:opacity-100',
      )}
    />
  )
}

/** Names an uploader: "You" for the reader (short form), an agent with its person (long form). */
export function useUploaderName() {
  const { t } = useTranslation('files')
  const me = useMe().data?.user.id
  return (uploader: FileUploader, long = false): string => {
    if (uploader.kind === 'agent') return agentName(uploader, long, t)
    if (isFromImport(uploader)) return t('library.fromImport', { name: uploader.name })
    const name = uploader.name ?? t('library.someone')
    return !long && me && uploader.user_id === me ? t('library.you') : name
  }
}

/**
 * An agent by the name its client gave, with its person in the long form; an
 * agent that gave none (a plain API token) is its person's agent.
 */
export function agentName(
  uploader: Pick<FileUploader, 'client_name' | 'owner_name'>,
  long: boolean,
  t: TFunction<'files'>,
): string {
  const owner = uploader.owner_name
  if (!uploader.client_name) {
    return owner ? t('library.ownerAgent', { owner }) : t('library.agent')
  }
  return long && owner
    ? t('library.agentOf', { name: uploader.client_name, owner })
    : uploader.client_name
}

/** Whether the reader is the person who uploaded. */
export function useIsMe() {
  const me = useMe().data?.user.id
  return (uploader: FileUploader) =>
    uploader.kind === 'person' && Boolean(me) && uploader.user_id === me
}

export function useBytes() {
  const { i18n } = useTranslation()
  return (bytes: number) => formatBytes(bytes, i18n.language)
}

/** Where a file is used: the first page, a copy of another file, or no page at all. */
export function UsedCell({ file, className }: { file: ProjectFile; className?: string }) {
  const { t } = useTranslation('files')
  if (file.copy_of) {
    return (
      <span className={cn('flex min-w-0 items-center gap-1.5 text-fg-subtle', className)}>
        <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-accent" />
        <span className="truncate" title={file.copy_of.name}>
          {t('library.row.copyOf', { name: middleTruncate(file.copy_of.name, 26) })}
        </span>
      </span>
    )
  }
  const first = file.used_in.first
  if (!file.used_in.count || !first) {
    return (
      <span className={cn('truncate text-fg-subtle', className)}>{t('library.row.noPage')}</span>
    )
  }
  return (
    <span className={cn('flex min-w-0 items-center gap-1.5 text-fg-muted', className)}>
      <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
      <span className="truncate">{first.title || t('library.untitled')}</span>
      {file.used_in.count > 1 ? (
        <span className="shrink-0 text-fg-subtle tabular-nums">+{file.used_in.count - 1}</span>
      ) : null}
    </span>
  )
}

/** "14:02": the time of day in the reader's language. */
export function formatTime(value: string | Date, language: string): string {
  return new Intl.DateTimeFormat(language, { hour: 'numeric', minute: '2-digit' }).format(
    new Date(value),
  )
}

/** "Tue 3 Nov 2026, 14:02": a full date for the details. */
export function formatFullDate(value: string | Date, language: string): string {
  return new Intl.DateTimeFormat(language, {
    weekday: 'short',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(value))
}

/** "3 Nov" this year, "3 Nov 2025" before: a date in a dense column. */
export function formatShortDate(value: string | Date, language: string): string {
  const date = new Date(value)
  return new Intl.DateTimeFormat(language, {
    day: 'numeric',
    month: 'short',
    year: date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
  }).format(date)
}
